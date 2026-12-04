#!/usr/bin/env node
import * as cdk from 'aws-cdk-lib';
import { ApiStack } from '../lib/api-stack';
import { resolveEnvConfig } from '../lib/config';
import { DatabaseStack } from '../lib/database-stack';
import { DemoStoreStack } from '../lib/demo-store-stack';
import { ObservabilityStack } from '../lib/observability-stack';
import { SecurityStack } from '../lib/security-stack';

const app = new cdk.App();
const config = resolveEnvConfig(app);

const region = String(
  app.node.tryGetContext('region') ?? process.env.CDK_DEFAULT_REGION ?? 'us-east-2',
);

const env: cdk.Environment = {
  account: process.env.CDK_DEFAULT_ACCOUNT,
  region,
};

const securityStack = new SecurityStack(app, `NemiPaySecurityStack-${config.envName}`, {
  env,
  config,
  description: `NemiPay KMS & IAM security foundation (${config.envName})`,
});

const databaseStack = new DatabaseStack(app, `NemiPayDatabaseStack-${config.envName}`, {
  env,
  config,
  kmsKey: securityStack.kmsKey,
  description: `NemiPay DynamoDB Single-Table storage (${config.envName})`,
});
databaseStack.addDependency(securityStack);

const apiStack = new ApiStack(app, `NemiPayApiStack-${config.envName}`, {
  env,
  config,
  table: databaseStack.table,
  kmsKey: securityStack.kmsKey,
  tenantSecretsArnPattern: securityStack.tenantSecretsArnPattern(),
  description: `NemiPay API Gateway, Python Lambdas, SQS & EventBridge (${config.envName})`,
});
apiStack.addDependency(databaseStack);
apiStack.addDependency(securityStack);

const observabilityStack = new ObservabilityStack(
  app,
  `NemiPayObservabilityStack-${config.envName}`,
  {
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
    description: `NemiPay CloudWatch dashboards and alarms (${config.envName})`,
  },
);
observabilityStack.addDependency(apiStack);

cdk.Tags.of(app).add('Project', 'nemipay-wordpress');
cdk.Tags.of(app).add('Environment', config.envName);
cdk.Tags.of(app).add('ManagedBy', 'aws-cdk');

const deployDemoStore =
  String(app.node.tryGetContext('deployDemoStore') ?? '').toLowerCase() === 'true';

if (deployDemoStore) {
  const demoAccount = process.env.CDK_DEFAULT_ACCOUNT ?? '868701002300';
  const demoApiBaseUrl = String(
    app.node.tryGetContext('demoApiBaseUrl') ??
      'https://f0hxiy9wm1.execute-api.us-east-2.amazonaws.com/dev',
  );
  new DemoStoreStack(app, `NemiPayDemoStoreStack-${config.envName}`, {
    env: { account: demoAccount, region },
    config,
    apiBaseUrl: demoApiBaseUrl,
    description: `NemiPay live WordPress + WooCommerce HTTPS demo store (${config.envName})`,
  });
}
