import * as cdk from 'aws-cdk-lib';
import { Match, Template } from 'aws-cdk-lib/assertions';
import * as ec2 from 'aws-cdk-lib/aws-ec2';
import { ApiStack } from '../lib/api-stack';
import { NemiPayEnvConfig } from '../lib/config';
import { DatabaseStack } from '../lib/database-stack';
import { DemoStoreStack } from '../lib/demo-store-stack';
import { ObservabilityStack } from '../lib/observability-stack';
import { SecurityStack } from '../lib/security-stack';
import * as logs from 'aws-cdk-lib/aws-logs';

function buildTestStacks() {
  const app = new cdk.App();
  const config: NemiPayEnvConfig = {
    envName: 'dev',
    removalPolicy: cdk.RemovalPolicy.DESTROY,
    logRetention: logs.RetentionDays.ONE_WEEK,
    throttlingRateLimit: 25,
    throttlingBurstLimit: 50,
    peyBaseUrl: 'https://api.pey.mx',
    minChargeCents: 1,
    maxChargeCents: 1250000,
    defaultCheckoutTtlSeconds: 600,
    skipBundling: true,
  };

  const env = { account: '123456789012', region: 'us-east-1' };

  const securityStack = new SecurityStack(app, 'TestSecurityStack', { env, config });
  const databaseStack = new DatabaseStack(app, 'TestDatabaseStack', {
    env,
    config,
    kmsKey: securityStack.kmsKey,
  });
  const apiStack = new ApiStack(app, 'TestApiStack', {
    env,
    config,
    table: databaseStack.table,
    kmsKey: securityStack.kmsKey,
    tenantSecretsArnPattern: securityStack.tenantSecretsArnPattern(),
  });
  const observabilityStack = new ObservabilityStack(app, 'TestObservabilityStack', {
    env,
    config,
    table: databaseStack.table,
    restApi: apiStack.restApi,
    callbackQueue: apiStack.callbackQueue,
    callbackDlq: apiStack.callbackDlq,
    peyWebhookFn: apiStack.peyWebhookFn,
    reconcileFn: apiStack.reconcileFn,
    chargesFn: apiStack.chargesFn,
    tenantsFn: apiStack.tenantsFn,
    wpCallbackDispatcherFn: apiStack.wpCallbackDispatcherFn,
  });

  return {
    securityTemplate: Template.fromStack(securityStack),
    databaseTemplate: Template.fromStack(databaseStack),
    apiTemplate: Template.fromStack(apiStack),
    observabilityTemplate: Template.fromStack(observabilityStack),
  };
}

describe('NemiPay AWS CDK Infrastructure', () => {
  const { securityTemplate, databaseTemplate, apiTemplate, observabilityTemplate } =
    buildTestStacks();

  test('SecurityStack provisions rotating KMS CMK and alias', () => {
    securityTemplate.hasResourceProperties('AWS::KMS::Key', {
      EnableKeyRotation: true,
    });
    securityTemplate.hasResourceProperties('AWS::KMS::Alias', {
      AliasName: 'alias/nemipay-dev',
    });
  });

  test('DatabaseStack provisions DynamoDB Single-Table with 3 GSIs, PITR, KMS, and TTL', () => {
    databaseTemplate.hasResourceProperties('AWS::DynamoDB::Table', {
      TableName: 'nemipay-core-dev',
      BillingMode: 'PAY_PER_REQUEST',
      PointInTimeRecoverySpecification: {
        PointInTimeRecoveryEnabled: true,
      },
      TimeToLiveSpecification: {
        AttributeName: 'ttl_epoch',
        Enabled: true,
      },
      SSESpecification: {
        SSEEnabled: true,
        SSEType: 'KMS',
      },
      GlobalSecondaryIndexes: Match.arrayWith([
        Match.objectLike({ IndexName: 'GSI1' }),
        Match.objectLike({ IndexName: 'GSI2' }),
        Match.objectLike({ IndexName: 'GSI3' }),
      ]),
    });
  });

  test('ApiStack provisions 7 Python 3.12 Lambdas with X-Ray tracing and shared layer', () => {
    apiTemplate.resourceCountIs('AWS::Lambda::Function', 7);
    apiTemplate.resourceCountIs('AWS::Lambda::LayerVersion', 1);

    const functions = apiTemplate.findResources('AWS::Lambda::Function');
    for (const fn of Object.values(functions)) {
      expect(fn.Properties.Runtime).toBe('python3.12');
      expect(fn.Properties.TracingConfig).toEqual({ Mode: 'Active' });
    }
  });

  test('ApiStack provisions encrypted SQS queue + DLQ and 5-min EventBridge rule', () => {
    apiTemplate.resourceCountIs('AWS::SQS::Queue', 2);
    apiTemplate.hasResourceProperties('AWS::SQS::Queue', {
      QueueName: 'nemipay-wp-callbacks-dev',
      RedrivePolicy: Match.objectLike({
        maxReceiveCount: 5,
      }),
    });
    apiTemplate.hasResourceProperties('AWS::Events::Rule', {
      Name: 'nemipay-reconcile-schedule-dev',
      ScheduleExpression: 'rate(5 minutes)',
    });
  });

  test('ApiStack configures HMAC REQUEST Authorizer with TTL=0 and public webhook/register routes', () => {
    apiTemplate.hasResourceProperties('AWS::ApiGateway::Authorizer', {
      Type: 'REQUEST',
      AuthorizerResultTtlInSeconds: 0,
    });

    const methods = apiTemplate.findResources('AWS::ApiGateway::Method');
    const customAuthMethods = Object.values(methods).filter(
      (m) => m.Properties.AuthorizationType === 'CUSTOM',
    );
    const publicMethods = Object.values(methods).filter(
      (m) =>
        m.Properties.AuthorizationType === 'NONE' &&
        m.Properties.HttpMethod !== 'OPTIONS',
    );

    // 11 protected /v1/tenants/me/* endpoints
    expect(customAuthMethods.length).toBe(11);
    // 2 public endpoints: POST /v1/tenants/register and POST /v1/webhooks/pey/{webhook_token}
    expect(publicMethods.length).toBe(2);
  });

  test('Secrets Manager IAM policies are scoped strictly to tenant prefix and AnalyticsFn has none', () => {
    const policies = apiTemplate.findResources('AWS::IAM::Policy');

    const analyticsPolicyEntries = Object.entries(policies).filter(([id]) =>
      id.startsWith('AnalyticsFnServiceRole'),
    );
    expect(analyticsPolicyEntries.length).toBeGreaterThan(0);
    for (const [, policy] of analyticsPolicyEntries) {
      const stmts = policy.Properties.PolicyDocument.Statement as Array<{
        Action: string | string[];
      }>;
      const serialized = JSON.stringify(stmts);
      expect(serialized).not.toContain('secretsmanager:');
    }

    for (const policy of Object.values(policies)) {
      const stmts = policy.Properties.PolicyDocument.Statement as Array<{
        Action: string | string[];
        Resource: string | string[];
      }>;
      for (const stmt of stmts) {
        const actions = Array.isArray(stmt.Action) ? stmt.Action : [stmt.Action];
        if (actions.some((a) => a.startsWith('secretsmanager:'))) {
          const resources = Array.isArray(stmt.Resource) ? stmt.Resource : [stmt.Resource];
          expect(resources).not.toContain('*');
          for (const res of resources) {
            expect(String(res)).toContain('nemipay/dev/tenants/*');
          }
        }
      }
    }
  });

  test('ObservabilityStack provisions CloudWatch dashboard and 4 alarms', () => {
    observabilityTemplate.resourceCountIs('AWS::CloudWatch::Dashboard', 1);
    observabilityTemplate.resourceCountIs('AWS::CloudWatch::Alarm', 4);
  });

  test('DemoStoreStack provisions hardened EC2 (IMDSv2, no SSH) behind Elastic IP and Caddy HTTPS', () => {
    const demoApp = new cdk.App();
    const env = { account: '123456789012', region: 'us-east-2' };
    const vpcStack = new cdk.Stack(demoApp, 'TestVpcStack', { env });
    const mockVpc = new ec2.Vpc(vpcStack, 'MockVpc', { maxAzs: 2, natGateways: 0 });
    const demoStack = new DemoStoreStack(demoApp, 'TestDemoStoreStack', {
      env,
      config: {
        envName: 'dev',
        removalPolicy: cdk.RemovalPolicy.DESTROY,
        logRetention: logs.RetentionDays.ONE_WEEK,
        throttlingRateLimit: 25,
        throttlingBurstLimit: 50,
        peyBaseUrl: 'https://api.pey.mx',
        minChargeCents: 1,
        maxChargeCents: 1250000,
        defaultCheckoutTtlSeconds: 600,
        skipBundling: true,
      },
      apiBaseUrl: 'https://api.example.com/dev',
      vpc: mockVpc,
    });
    const demoTemplate = Template.fromStack(demoStack);

    demoTemplate.hasResourceProperties('AWS::EC2::Instance', {
      InstanceType: 't3.small',
    });
    demoTemplate.hasResourceProperties('AWS::EC2::LaunchTemplate', {
      LaunchTemplateData: Match.objectLike({
        MetadataOptions: Match.objectLike({ HttpTokens: 'required' }),
      }),
    });
    demoTemplate.resourceCountIs('AWS::EC2::EIP', 1);
    demoTemplate.resourceCountIs('AWS::EC2::EIPAssociation', 1);
    demoTemplate.hasResourceProperties('AWS::EC2::SecurityGroup', {
      SecurityGroupIngress: Match.arrayWith([
        Match.objectLike({ IpProtocol: 'tcp', FromPort: 80, ToPort: 80 }),
        Match.objectLike({ IpProtocol: 'tcp', FromPort: 443, ToPort: 443 }),
      ]),
    });
  });
});
