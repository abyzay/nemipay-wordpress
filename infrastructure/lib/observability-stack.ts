import * as cdk from 'aws-cdk-lib';
import * as apigateway from 'aws-cdk-lib/aws-apigateway';
import * as cloudwatch from 'aws-cdk-lib/aws-cloudwatch';
import * as dynamodb from 'aws-cdk-lib/aws-dynamodb';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as sqs from 'aws-cdk-lib/aws-sqs';
import { Construct } from 'constructs';
import { NemiPayEnvConfig } from './config';

export interface ObservabilityStackProps extends cdk.StackProps {
  config: NemiPayEnvConfig;
  table: dynamodb.ITable;
  restApi: apigateway.RestApi;
  callbackQueue: sqs.IQueue;
  callbackDlq: sqs.IQueue;
  peyWebhookFn: lambda.IFunction;
  reconcileFn: lambda.IFunction;
  chargesFn: lambda.IFunction;
  tenantsFn: lambda.IFunction;
  wpCallbackDispatcherFn: lambda.IFunction;
}

export class ObservabilityStack extends cdk.Stack {
  public readonly dashboard: cloudwatch.Dashboard;
  public readonly api5xxAlarm: cloudwatch.Alarm;
  public readonly webhookErrorsAlarm: cloudwatch.Alarm;
  public readonly dlqVisibleAlarm: cloudwatch.Alarm;
  public readonly reconcileErrorsAlarm: cloudwatch.Alarm;

  constructor(scope: Construct, id: string, props: ObservabilityStackProps) {
    super(scope, id, props);

    const envName = props.config.envName;

    this.api5xxAlarm = new cloudwatch.Alarm(this, 'Api5xxErrorsAlarm', {
      alarmName: `nemipay-${envName}-api-5xx-errors`,
      alarmDescription: 'Triggers when API Gateway returns 5XX errors',
      metric: props.restApi.metricServerError({
        period: cdk.Duration.minutes(5),
        statistic: 'Sum',
      }),
      threshold: 1,
      evaluationPeriods: 1,
      treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
    });

    this.webhookErrorsAlarm = new cloudwatch.Alarm(this, 'WebhookLambdaErrorsAlarm', {
      alarmName: `nemipay-${envName}-webhook-lambda-errors`,
      alarmDescription: 'Triggers when Pey webhook receiver Lambda fails',
      metric: props.peyWebhookFn.metricErrors({
        period: cdk.Duration.minutes(5),
        statistic: 'Sum',
      }),
      threshold: 1,
      evaluationPeriods: 1,
      treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
    });

    this.dlqVisibleAlarm = new cloudwatch.Alarm(this, 'CallbackDlqVisibleAlarm', {
      alarmName: `nemipay-${envName}-callback-dlq-visible`,
      alarmDescription: 'Triggers when a WordPress payment callback lands in the DLQ',
      metric: props.callbackDlq.metricApproximateNumberOfMessagesVisible({
        period: cdk.Duration.minutes(5),
        statistic: 'Maximum',
      }),
      threshold: 1,
      evaluationPeriods: 1,
      treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
    });

    this.reconcileErrorsAlarm = new cloudwatch.Alarm(this, 'ReconcileLambdaErrorsAlarm', {
      alarmName: `nemipay-${envName}-reconcile-lambda-errors`,
      alarmDescription: 'Triggers when scheduled charge reconciliation Lambda fails',
      metric: props.reconcileFn.metricErrors({
        period: cdk.Duration.minutes(15),
        statistic: 'Sum',
      }),
      threshold: 1,
      evaluationPeriods: 1,
      treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
    });

    this.dashboard = new cloudwatch.Dashboard(this, 'NemiPayDashboard', {
      dashboardName: `NemiPay-${envName}`,
    });

    this.dashboard.addWidgets(
      new cloudwatch.GraphWidget({
        title: 'API Gateway Requests & Errors',
        width: 12,
        left: [
          props.restApi.metricCount({ period: cdk.Duration.minutes(5) }),
          props.restApi.metricClientError({ period: cdk.Duration.minutes(5) }),
          props.restApi.metricServerError({ period: cdk.Duration.minutes(5) }),
        ],
      }),
      new cloudwatch.GraphWidget({
        title: 'API Gateway Latency (p50 / p95)',
        width: 12,
        left: [
          props.restApi.metricLatency({ period: cdk.Duration.minutes(5), statistic: 'p50' }),
          props.restApi.metricLatency({ period: cdk.Duration.minutes(5), statistic: 'p95' }),
        ],
      }),
      new cloudwatch.GraphWidget({
        title: 'Lambda Function Errors',
        width: 12,
        left: [
          props.tenantsFn.metricErrors({ period: cdk.Duration.minutes(5) }),
          props.chargesFn.metricErrors({ period: cdk.Duration.minutes(5) }),
          props.peyWebhookFn.metricErrors({ period: cdk.Duration.minutes(5) }),
          props.wpCallbackDispatcherFn.metricErrors({ period: cdk.Duration.minutes(5) }),
          props.reconcileFn.metricErrors({ period: cdk.Duration.minutes(5) }),
        ],
      }),
      new cloudwatch.GraphWidget({
        title: 'SQS Callback Queue & DLQ Depth',
        width: 12,
        left: [
          props.callbackQueue.metricApproximateNumberOfMessagesVisible({
            period: cdk.Duration.minutes(5),
          }),
          props.callbackDlq.metricApproximateNumberOfMessagesVisible({
            period: cdk.Duration.minutes(5),
          }),
        ],
      }),
      new cloudwatch.GraphWidget({
        title: 'DynamoDB Throttles',
        width: 24,
        left: [
          props.table.metricThrottledRequestsForOperations({
            operations: [dynamodb.Operation.GET_ITEM, dynamodb.Operation.PUT_ITEM, dynamodb.Operation.QUERY],
            period: cdk.Duration.minutes(5),
          }),
        ],
      }),
    );

    new cdk.CfnOutput(this, 'DashboardName', {
      value: this.dashboard.dashboardName,
      description: 'CloudWatch Dashboard name',
    });
  }
}
