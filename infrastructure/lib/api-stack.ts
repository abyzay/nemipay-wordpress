import { execFileSync } from 'child_process';
import * as fs from 'fs';
import * as path from 'path';
import * as cdk from 'aws-cdk-lib';
import * as apigateway from 'aws-cdk-lib/aws-apigateway';
import * as dynamodb from 'aws-cdk-lib/aws-dynamodb';
import * as events from 'aws-cdk-lib/aws-events';
import * as targets from 'aws-cdk-lib/aws-events-targets';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as kms from 'aws-cdk-lib/aws-kms';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import { SqsEventSource } from 'aws-cdk-lib/aws-lambda-event-sources';
import * as logs from 'aws-cdk-lib/aws-logs';
import * as sqs from 'aws-cdk-lib/aws-sqs';
import * as wafv2 from 'aws-cdk-lib/aws-wafv2';
import { Construct } from 'constructs';
import { NemiPayEnvConfig } from './config';

export interface ApiStackProps extends cdk.StackProps {
  config: NemiPayEnvConfig;
  table: dynamodb.ITable;
  kmsKey: kms.IKey;
  tenantSecretsArnPattern: string;
}

export class ApiStack extends cdk.Stack {
  public readonly restApi: apigateway.RestApi;
  public readonly callbackQueue: sqs.Queue;
  public readonly callbackDlq: sqs.Queue;
  public readonly authorizerFn: lambda.Function;
  public readonly tenantsFn: lambda.Function;
  public readonly chargesFn: lambda.Function;
  public readonly analyticsFn: lambda.Function;
  public readonly peyWebhookFn: lambda.Function;
  public readonly wpCallbackDispatcherFn: lambda.Function;
  public readonly reconcileFn: lambda.Function;

  constructor(scope: Construct, id: string, props: ApiStackProps) {
    super(scope, id, props);

    const { config, table, kmsKey, tenantSecretsArnPattern } = props;
    const envName = config.envName;
    const backendRoot = path.resolve(__dirname, '../../backend');
    const backendSrc = path.resolve(backendRoot, 'src');

    // ------------------------------------------------------------------
    // SQS Callback Queue + Dead Letter Queue (KMS encrypted + SSL)
    // ------------------------------------------------------------------
    this.callbackDlq = new sqs.Queue(this, 'WpCallbackDlq', {
      queueName: `nemipay-wp-callbacks-dlq-${envName}`,
      encryption: sqs.QueueEncryption.KMS,
      encryptionMasterKey: kmsKey,
      retentionPeriod: cdk.Duration.days(14),
      enforceSSL: true,
      removalPolicy: config.removalPolicy,
    });

    this.callbackQueue = new sqs.Queue(this, 'WpCallbackQueue', {
      queueName: `nemipay-wp-callbacks-${envName}`,
      encryption: sqs.QueueEncryption.KMS,
      encryptionMasterKey: kmsKey,
      visibilityTimeout: cdk.Duration.seconds(180),
      retentionPeriod: cdk.Duration.days(4),
      enforceSSL: true,
      deadLetterQueue: {
        queue: this.callbackDlq,
        maxReceiveCount: 5,
      },
      removalPolicy: config.removalPolicy,
    });

    // ------------------------------------------------------------------
    // Shared Python 3.12 Dependencies Layer + Source Code Asset
    // ------------------------------------------------------------------
    const depsLayer = new lambda.LayerVersion(this, 'NemiPayPythonDepsLayer', {
      layerVersionName: `nemipay-python-deps-${envName}`,
      compatibleRuntimes: [lambda.Runtime.PYTHON_3_12],
      description: 'Python 3.12 runtime dependencies for NemiPay Lambda functions',
      code: lambda.Code.fromAsset(backendRoot, {
        assetHash: config.skipBundling ? 'skip-bundling-placeholder' : undefined,
        exclude: [
          '.venv/**',
          'tests/**',
          'src/**',
          '.pytest_cache/**',
          '.ruff_cache/**',
          '**/__pycache__/**',
          'local_server.py',
          '.local_secrets.json',
        ],
        bundling: {
          image: lambda.Runtime.PYTHON_3_12.bundlingImage,
          command: [
            'bash',
            '-c',
            'pip install --no-cache-dir -r requirements.txt -t /asset-output/python && rm -rf /asset-output/python/*.dist-info',
          ],
          local: {
            tryBundle(outputDir: string): boolean {
              const pythonOutDir = path.join(outputDir, 'python');
              fs.mkdirSync(pythonOutDir, { recursive: true });

              if (config.skipBundling) {
                fs.writeFileSync(path.join(pythonOutDir, '.keep'), '');
                return true;
              }

              const pipCandidates = [
                path.join(backendRoot, '.venv', 'Scripts', 'pip.exe'),
                path.join(backendRoot, '.venv', 'bin', 'pip'),
                'pip3',
                'pip',
              ];
              const pipCmd = pipCandidates.find(
                (candidate) => candidate === 'pip3' || candidate === 'pip' || fs.existsSync(candidate),
              );
              if (!pipCmd) {
                return false;
              }

              try {
                execFileSync(
                  pipCmd,
                  [
                    'install',
                    '--no-cache-dir',
                    '-r',
                    path.join(backendRoot, 'requirements.txt'),
                    '-t',
                    pythonOutDir,
                    '--platform',
                    'manylinux2014_x86_64',
                    '--platform',
                    'manylinux_2_28_x86_64',
                    '--implementation',
                    'cp',
                    '--python-version',
                    '3.12',
                    '--only-binary=:all:',
                    '--upgrade',
                  ],
                  { stdio: 'inherit' },
                );
                return true;
              } catch {
                return false;
              }
            },
          },
        },
      }),
    });

    const sourceCode = lambda.Code.fromAsset(backendSrc, {
      exclude: ['**/__pycache__/**', '**/*.pyc'],
    });

    const commonEnv: Record<string, string> = {
      ENV: envName,
      DYNAMODB_TABLE_NAME: table.tableName,
      KMS_KEY_ID: kmsKey.keyArn,
      PEY_BASE_URL: config.peyBaseUrl,
      MIN_CHARGE_CENTS: String(config.minChargeCents),
      MAX_CHARGE_CENTS: String(config.maxChargeCents),
      DEFAULT_CHECKOUT_TTL_SECONDS: String(config.defaultCheckoutTtlSeconds),
      LOG_LEVEL: envName === 'prod' ? 'INFO' : 'DEBUG',
    };

    const createPythonLambda = (
      constructId: string,
      opts: {
        functionName: string;
        handler: string;
        memorySize: number;
        timeoutSeconds: number;
        serviceName: string;
        reservedConcurrentExecutions?: number;
        extraEnv?: Record<string, string>;
      },
    ): lambda.Function => {
      const logGroup = new logs.LogGroup(this, `${constructId}LogGroup`, {
        logGroupName: `/aws/lambda/${opts.functionName}`,
        retention: config.logRetention,
        removalPolicy: config.removalPolicy,
      });

      return new lambda.Function(this, constructId, {
        functionName: opts.functionName,
        runtime: lambda.Runtime.PYTHON_3_12,
        handler: opts.handler,
        code: sourceCode,
        layers: [depsLayer],
        memorySize: opts.memorySize,
        timeout: cdk.Duration.seconds(opts.timeoutSeconds),
        reservedConcurrentExecutions: opts.reservedConcurrentExecutions,
        tracing: lambda.Tracing.ACTIVE,
        logGroup,
        environment: {
          ...commonEnv,
          POWERTOOLS_SERVICE_NAME: opts.serviceName,
          ...(opts.extraEnv ?? {}),
        },
      });
    };

    // Scoped Secrets Manager IAM policy statements (never wildcard *)
    const secretsReadPolicy = new iam.PolicyStatement({
      effect: iam.Effect.ALLOW,
      actions: ['secretsmanager:GetSecretValue'],
      resources: [tenantSecretsArnPattern],
    });

    const secretsWritePolicy = new iam.PolicyStatement({
      effect: iam.Effect.ALLOW,
      actions: [
        'secretsmanager:CreateSecret',
        'secretsmanager:PutSecretValue',
        'secretsmanager:GetSecretValue',
        'secretsmanager:UpdateSecret',
      ],
      resources: [tenantSecretsArnPattern],
    });

    // ------------------------------------------------------------------
    // 7 Python 3.12 Lambda Functions
    // ------------------------------------------------------------------
    this.authorizerFn = createPythonLambda('AuthorizerFn', {
      functionName: `nemipay-authorizer-${envName}`,
      handler: 'handlers.authorizer.handler',
      memorySize: 512,
      timeoutSeconds: 10,
      serviceName: 'nemipay-authorizer',
    });
    table.grantReadWriteData(this.authorizerFn);
    this.authorizerFn.addToRolePolicy(secretsReadPolicy);
    kmsKey.grantDecrypt(this.authorizerFn);

    const tenantsExtraEnv: Record<string, string> = {};
    if (config.registrationTokenSecretArn) {
      tenantsExtraEnv.REGISTRATION_TOKEN_SECRET_ARN = config.registrationTokenSecretArn;
    } else if (config.registrationToken) {
      tenantsExtraEnv.REGISTRATION_TOKEN = config.registrationToken;
    }

    this.tenantsFn = createPythonLambda('TenantsFn', {
      functionName: `nemipay-tenants-${envName}`,
      handler: 'handlers.tenants.handler',
      memorySize: 512,
      timeoutSeconds: 20,
      serviceName: 'nemipay-tenants',
      reservedConcurrentExecutions: config.publicRouteReservedConcurrency,
      extraEnv: Object.keys(tenantsExtraEnv).length > 0 ? tenantsExtraEnv : undefined,
    });
    table.grantReadWriteData(this.tenantsFn);
    this.tenantsFn.addToRolePolicy(secretsWritePolicy);
    if (config.registrationTokenSecretArn) {
      this.tenantsFn.addToRolePolicy(
        new iam.PolicyStatement({
          effect: iam.Effect.ALLOW,
          actions: ['secretsmanager:GetSecretValue'],
          resources: [config.registrationTokenSecretArn],
        }),
      );
    }
    kmsKey.grantEncryptDecrypt(this.tenantsFn);

    this.chargesFn = createPythonLambda('ChargesFn', {
      functionName: `nemipay-charges-${envName}`,
      handler: 'handlers.charges.handler',
      memorySize: 512,
      timeoutSeconds: 20,
      serviceName: 'nemipay-charges',
      extraEnv: {
        WP_CALLBACK_QUEUE_URL: this.callbackQueue.queueUrl,
      },
    });
    table.grantReadWriteData(this.chargesFn);
    this.chargesFn.addToRolePolicy(secretsReadPolicy);
    kmsKey.grantDecrypt(this.chargesFn);
    this.callbackQueue.grantSendMessages(this.chargesFn);

    // Least privilege: AnalyticsFn has read-only DynamoDB access and ZERO Secrets Manager permissions
    this.analyticsFn = createPythonLambda('AnalyticsFn', {
      functionName: `nemipay-analytics-${envName}`,
      handler: 'handlers.analytics.handler',
      memorySize: 256,
      timeoutSeconds: 15,
      serviceName: 'nemipay-analytics',
    });
    table.grantReadData(this.analyticsFn);
    kmsKey.grantDecrypt(this.analyticsFn);

    this.peyWebhookFn = createPythonLambda('PeyWebhookFn', {
      functionName: `nemipay-pey-webhook-${envName}`,
      handler: 'handlers.pey_webhook.handler',
      memorySize: 512,
      timeoutSeconds: 20,
      serviceName: 'nemipay-pey-webhook',
      reservedConcurrentExecutions: config.publicRouteReservedConcurrency,
      extraEnv: {
        WP_CALLBACK_QUEUE_URL: this.callbackQueue.queueUrl,
      },
    });
    table.grantReadWriteData(this.peyWebhookFn);
    this.peyWebhookFn.addToRolePolicy(secretsReadPolicy);
    kmsKey.grantDecrypt(this.peyWebhookFn);
    this.callbackQueue.grantSendMessages(this.peyWebhookFn);

    this.wpCallbackDispatcherFn = createPythonLambda('WpCallbackDispatcherFn', {
      functionName: `nemipay-wp-callback-dispatcher-${envName}`,
      handler: 'handlers.wp_callback_dispatcher.handler',
      memorySize: 256,
      timeoutSeconds: 60,
      serviceName: 'nemipay-wp-callback-dispatcher',
    });
    table.grantReadWriteData(this.wpCallbackDispatcherFn);
    this.wpCallbackDispatcherFn.addToRolePolicy(secretsReadPolicy);
    kmsKey.grantDecrypt(this.wpCallbackDispatcherFn);
    this.wpCallbackDispatcherFn.addEventSource(
      new SqsEventSource(this.callbackQueue, {
        batchSize: 5,
        reportBatchItemFailures: true,
      }),
    );

    this.reconcileFn = createPythonLambda('ReconcileFn', {
      functionName: `nemipay-reconcile-${envName}`,
      handler: 'handlers.reconcile.handler',
      memorySize: 512,
      timeoutSeconds: 60,
      serviceName: 'nemipay-reconciler',
      extraEnv: {
        WP_CALLBACK_QUEUE_URL: this.callbackQueue.queueUrl,
      },
    });
    table.grantReadWriteData(this.reconcileFn);
    this.reconcileFn.addToRolePolicy(secretsReadPolicy);
    kmsKey.grantDecrypt(this.reconcileFn);
    this.callbackQueue.grantSendMessages(this.reconcileFn);

    // Scheduled EventBridge reconciliation every 5 minutes
    new events.Rule(this, 'NemiPayReconcileSchedule', {
      ruleName: `nemipay-reconcile-schedule-${envName}`,
      description: 'Reconciles pending CoDi charges and expires overdue QRs every 5 minutes',
      schedule: events.Schedule.rate(cdk.Duration.minutes(5)),
      targets: [new targets.LambdaFunction(this.reconcileFn)],
    });

    // ------------------------------------------------------------------
    // API Gateway REST API + HMAC Request Authorizer
    // ------------------------------------------------------------------
    const apiAccessLogGroup = new logs.LogGroup(this, 'ApiGatewayAccessLogs', {
      logGroupName: `/aws/apigateway/nemipay-api-${envName}`,
      retention: config.logRetention,
      removalPolicy: config.removalPolicy,
    });

    this.restApi = new apigateway.RestApi(this, 'NemiPayRestApi', {
      restApiName: `nemipay-api-${envName}`,
      description: `NemiPay WooCommerce CoDi Gateway REST API (${envName})`,
      endpointConfiguration: {
        types: [apigateway.EndpointType.REGIONAL],
      },
      deployOptions: {
        stageName: envName,
        tracingEnabled: true,
        metricsEnabled: true,
        throttlingRateLimit: config.throttlingRateLimit,
        throttlingBurstLimit: config.throttlingBurstLimit,
        methodOptions: {
          '/v1/tenants/register/POST': {
            throttlingRateLimit: envName === 'prod' ? 5 : 2,
            throttlingBurstLimit: envName === 'prod' ? 10 : 5,
          },
          '/v1/webhooks/pey/{webhook_token}/POST': {
            throttlingRateLimit: envName === 'prod' ? 50 : 15,
            throttlingBurstLimit: envName === 'prod' ? 100 : 30,
          },
        },
        loggingLevel: apigateway.MethodLoggingLevel.INFO,
        dataTraceEnabled: false,
        accessLogDestination: new apigateway.LogGroupLogDestination(apiAccessLogGroup),
        accessLogFormat: apigateway.AccessLogFormat.jsonWithStandardFields({
          caller: true,
          httpMethod: true,
          ip: true,
          protocol: true,
          requestTime: true,
          resourcePath: true,
          responseLength: true,
          status: true,
          user: true,
        }),
      },
    });

    // Inject API_PUBLIC_BASE_URL without creating a circular dependency on Deployment
    this.tenantsFn.addEnvironment(
      'API_PUBLIC_BASE_URL',
      cdk.Fn.sub('https://${ApiId}.execute-api.${AWS::Region}.amazonaws.com/${Stage}', {
        ApiId: this.restApi.restApiId,
        Stage: envName,
      }),
    );

    const hmacAuthorizer = new apigateway.RequestAuthorizer(this, 'NemiPayHmacAuthorizer', {
      authorizerName: `nemipay-hmac-authorizer-${envName}`,
      handler: this.authorizerFn,
      resultsCacheTtl: cdk.Duration.seconds(0),
      identitySources: [
        apigateway.IdentitySource.header('X-NemiPay-Tenant-Id'),
        apigateway.IdentitySource.header('X-NemiPay-Timestamp'),
        apigateway.IdentitySource.header('X-NemiPay-Nonce'),
        apigateway.IdentitySource.header('X-NemiPay-Content-Sha256'),
        apigateway.IdentitySource.header('X-NemiPay-Signature'),
      ],
    });

    const authMethodOpts: apigateway.MethodOptions = {
      authorizer: hmacAuthorizer,
      authorizationType: apigateway.AuthorizationType.CUSTOM,
    };

    const tenantsIntegration = new apigateway.LambdaIntegration(this.tenantsFn, { proxy: true });
    const chargesIntegration = new apigateway.LambdaIntegration(this.chargesFn, { proxy: true });
    const analyticsIntegration = new apigateway.LambdaIntegration(this.analyticsFn, { proxy: true });
    const webhookIntegration = new apigateway.LambdaIntegration(this.peyWebhookFn, { proxy: true });

    // /v1
    const v1 = this.restApi.root.addResource('v1');

    // /v1/tenants
    const tenantsRes = v1.addResource('tenants');
    const registerRes = tenantsRes.addResource('register');
    registerRes.addMethod('POST', tenantsIntegration); // Public registration endpoint

    // /v1/tenants/me/*
    const meRes = tenantsRes.addResource('me');

    meRes.addResource('pey-config').addMethod('PUT', tenantsIntegration, authMethodOpts);

    meRes
      .addResource('credentials')
      .addResource('rotate')
      .addMethod('POST', tenantsIntegration, authMethodOpts);

    meRes.addResource('status').addMethod('GET', tenantsIntegration, authMethodOpts);

    const bankAccountsRes = meRes.addResource('bank-accounts');
    bankAccountsRes.addMethod('POST', tenantsIntegration, authMethodOpts);
    bankAccountsRes.addResource('current').addMethod('GET', tenantsIntegration, authMethodOpts);

    meRes
      .addResource('diagnostics')
      .addResource('audit-logs')
      .addMethod('GET', tenantsIntegration, authMethodOpts);

    // /v1/tenants/me/charges/*
    const chargesRes = meRes.addResource('charges');
    chargesRes.addMethod('POST', chargesIntegration, authMethodOpts);
    chargesRes.addMethod('GET', chargesIntegration, authMethodOpts);

    const chargeByIdRes = chargesRes.addResource('{charge_id}');
    chargeByIdRes.addMethod('GET', chargesIntegration, authMethodOpts);
    chargeByIdRes.addResource('cancel').addMethod('POST', chargesIntegration, authMethodOpts);

    // /v1/tenants/me/analytics/summary
    meRes
      .addResource('analytics')
      .addResource('summary')
      .addMethod('GET', analyticsIntegration, authMethodOpts);

    // /v1/webhooks/pey/{webhook_token} (Public Standard Webhooks endpoint)
    v1.addResource('webhooks')
      .addResource('pey')
      .addResource('{webhook_token}')
      .addMethod('POST', webhookIntegration);

    if (config.enableWaf) {
      const webAcl = new wafv2.CfnWebACL(this, 'NemiPayApiWaf', {
        name: `nemipay-api-waf-${envName}`,
        scope: 'REGIONAL',
        defaultAction: { allow: {} },
        visibilityConfig: {
          cloudWatchMetricsEnabled: true,
          metricName: `NemiPayApiWaf-${envName}`,
          sampledRequestsEnabled: true,
        },
        rules: [
          {
            name: 'AWSManagedRulesCommonRuleSet',
            priority: 1,
            overrideAction: { none: {} },
            statement: {
              managedRuleGroupStatement: {
                vendorName: 'AWS',
                name: 'AWSManagedRulesCommonRuleSet',
              },
            },
            visibilityConfig: {
              cloudWatchMetricsEnabled: true,
              metricName: `NemiPayCommonRules-${envName}`,
              sampledRequestsEnabled: true,
            },
          },
          {
            name: 'IpRateLimit2000',
            priority: 2,
            action: { block: {} },
            statement: {
              rateBasedStatement: {
                limit: 2000,
                aggregateKeyType: 'IP',
              },
            },
            visibilityConfig: {
              cloudWatchMetricsEnabled: true,
              metricName: `NemiPayIpRateLimit-${envName}`,
              sampledRequestsEnabled: true,
            },
          },
        ],
      });

      new wafv2.CfnWebACLAssociation(this, 'NemiPayApiWafAssoc', {
        resourceArn: this.restApi.deploymentStage.stageArn,
        webAclArn: webAcl.attrArn,
      });
    }

    // ------------------------------------------------------------------
    // Stack Outputs
    // ------------------------------------------------------------------
    const apiBaseUrl = cdk.Fn.sub(
      'https://${ApiId}.execute-api.${AWS::Region}.amazonaws.com/${Stage}',
      {
        ApiId: this.restApi.restApiId,
        Stage: envName,
      },
    );

    new cdk.CfnOutput(this, 'ApiBaseUrl', {
      value: apiBaseUrl,
      description: 'Base URL for WordPress plugin configuration',
    });

    new cdk.CfnOutput(this, 'WebhookBaseUrl', {
      value: `${apiBaseUrl}/v1/webhooks/pey`,
      description: 'Base prefix for per-tenant Pey webhook URLs',
    });

    new cdk.CfnOutput(this, 'CallbackQueueUrl', {
      value: this.callbackQueue.queueUrl,
      description: 'SQS queue URL for WordPress payment callbacks',
    });

    new cdk.CfnOutput(this, 'CallbackDlqUrl', {
      value: this.callbackDlq.queueUrl,
      description: 'SQS dead-letter queue URL for failed WordPress callbacks',
    });
  }
}
