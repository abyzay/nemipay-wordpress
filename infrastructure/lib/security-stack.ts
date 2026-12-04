import * as cdk from 'aws-cdk-lib';
import * as kms from 'aws-cdk-lib/aws-kms';
import { Construct } from 'constructs';
import { NemiPayEnvConfig } from './config';

export interface SecurityStackProps extends cdk.StackProps {
  config: NemiPayEnvConfig;
}

export class SecurityStack extends cdk.Stack {
  public readonly kmsKey: kms.Key;
  private readonly envName: string;

  constructor(scope: Construct, id: string, props: SecurityStackProps) {
    super(scope, id, props);
    this.envName = props.config.envName;

    this.kmsKey = new kms.Key(this, 'NemiPayKmsKey', {
      alias: `alias/nemipay-${this.envName}`,
      description: `KMS CMK for NemiPay ${this.envName} DynamoDB, SQS, and Secrets Manager`,
      enableKeyRotation: true,
      removalPolicy: props.config.removalPolicy,
    });

    new cdk.CfnOutput(this, 'KmsKeyArn', {
      value: this.kmsKey.keyArn,
      description: 'KMS key ARN used for NemiPay tenant secrets, DynamoDB, and SQS',
    });
  }

  public tenantSecretsArnPattern(): string {
    return `arn:aws:secretsmanager:${this.region}:${this.account}:secret:nemipay/${this.envName}/tenants/*`;
  }
}
