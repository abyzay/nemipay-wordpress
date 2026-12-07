import * as cdk from 'aws-cdk-lib';
import * as logs from 'aws-cdk-lib/aws-logs';
import { Construct } from 'constructs';

export type EnvironmentName = 'dev' | 'staging' | 'prod';

export interface NemiPayEnvConfig {
  envName: EnvironmentName;
  removalPolicy: cdk.RemovalPolicy;
  logRetention: logs.RetentionDays;
  throttlingRateLimit: number;
  throttlingBurstLimit: number;
  peyBaseUrl: string;
  minChargeCents: number;
  maxChargeCents: number;
  defaultCheckoutTtlSeconds: number;
  registrationToken?: string;
  registrationTokenSecretArn?: string;
  enableWaf: boolean;
  publicRouteReservedConcurrency?: number;
  skipBundling: boolean;
}

export function resolveEnvConfig(scope: Construct): NemiPayEnvConfig {
  const rawEnv = String(scope.node.tryGetContext('env') ?? process.env.NEMIPAY_ENV ?? 'dev').toLowerCase();
  const envName: EnvironmentName =
    rawEnv === 'prod' || rawEnv === 'staging' || rawEnv === 'dev' ? rawEnv : 'dev';

  const isProd = envName === 'prod';
  const skipBundlingCtx = String(scope.node.tryGetContext('skipBundling') ?? '').toLowerCase();
  const skipBundling =
    skipBundlingCtx === 'true' ||
    String(process.env.SKIP_PYTHON_BUNDLING ?? '').toLowerCase() === 'true';

  const registrationToken =
    scope.node.tryGetContext('registrationToken') ?? process.env.NEMIPAY_REGISTRATION_TOKEN;
  const registrationTokenSecretArn =
    scope.node.tryGetContext('registrationTokenSecretArn') ??
    process.env.NEMIPAY_REGISTRATION_TOKEN_SECRET_ARN;
  const enableWafCtx = scope.node.tryGetContext('enableWaf');
  const enableWaf =
    enableWafCtx !== undefined
      ? String(enableWafCtx).toLowerCase() === 'true'
      : envName !== 'dev';
  const concurrencyCtx = scope.node.tryGetContext('publicRouteReservedConcurrency');
  const publicRouteReservedConcurrency =
    concurrencyCtx !== undefined ? Number(concurrencyCtx) : isProd ? 25 : undefined;

  return {
    envName,
    removalPolicy: isProd ? cdk.RemovalPolicy.RETAIN : cdk.RemovalPolicy.DESTROY,
    logRetention: isProd ? logs.RetentionDays.ONE_MONTH : logs.RetentionDays.ONE_WEEK,
    throttlingRateLimit: isProd ? 100 : 25,
    throttlingBurstLimit: isProd ? 200 : 50,
    peyBaseUrl: String(scope.node.tryGetContext('peyBaseUrl') ?? 'https://api.pey.mx'),
    minChargeCents: Number(scope.node.tryGetContext('minChargeCents') ?? 1),
    maxChargeCents: Number(scope.node.tryGetContext('maxChargeCents') ?? 1250000),
    defaultCheckoutTtlSeconds: Number(scope.node.tryGetContext('defaultCheckoutTtlSeconds') ?? 600),
    registrationToken: registrationToken ? String(registrationToken) : undefined,
    registrationTokenSecretArn: registrationTokenSecretArn
      ? String(registrationTokenSecretArn)
      : undefined,
    enableWaf,
    publicRouteReservedConcurrency,
    skipBundling,
  };
}
