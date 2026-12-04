import * as path from 'path';
import * as cdk from 'aws-cdk-lib';
import * as ec2 from 'aws-cdk-lib/aws-ec2';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as s3assets from 'aws-cdk-lib/aws-s3-assets';
import * as secretsmanager from 'aws-cdk-lib/aws-secretsmanager';
import { Construct } from 'constructs';
import { NemiPayEnvConfig } from './config';

export interface DemoStoreStackProps extends cdk.StackProps {
  config: NemiPayEnvConfig;
  apiBaseUrl: string;
  vpc?: ec2.IVpc;
}

export class DemoStoreStack extends cdk.Stack {
  public readonly instance: ec2.Instance;
  public readonly wpAdminSecret: secretsmanager.Secret;
  public readonly elasticIp: ec2.CfnEIP;

  constructor(scope: Construct, id: string, props: DemoStoreStackProps) {
    super(scope, id, props);

    const { envName } = props.config;
    const vpc =
      props.vpc ??
      ec2.Vpc.fromLookup(this, 'DefaultVpc', {
        isDefault: true,
      });

    // Dynamic secret names avoid Secrets Manager deletion-window collisions across re-deploys
    this.wpAdminSecret = new secretsmanager.Secret(this, 'DemoStoreWpAdminSecret', {
      description: `WordPress Admin credentials for live NemiPay WooCommerce demo store (${envName})`,
      removalPolicy: cdk.RemovalPolicy.DESTROY,
      generateSecretString: {
        secretStringTemplate: JSON.stringify({ username: 'admin' }),
        generateStringKey: 'password',
        passwordLength: 20,
        excludePunctuation: true,
      },
    });

    const dbSecret = new secretsmanager.Secret(this, 'DemoStoreDbSecret', {
      description: `MariaDB credentials for live NemiPay WooCommerce demo store (${envName})`,
      removalPolicy: cdk.RemovalPolicy.DESTROY,
      generateSecretString: {
        secretStringTemplate: JSON.stringify({ username: 'wordpress' }),
        generateStringKey: 'password',
        passwordLength: 24,
        excludePunctuation: true,
      },
    });

    const pluginZipAsset = new s3assets.Asset(this, 'NemiPayPluginZipAsset', {
      path: path.resolve(__dirname, '../../dist/nemipay-wordpress.zip'),
    });

    const webSg = new ec2.SecurityGroup(this, 'DemoStoreWebSg', {
      vpc,
      securityGroupName: `nemipay-demo-wp-sg-${envName}`,
      description: 'Allow HTTP (ACME/redirect) and HTTPS (443) for Caddy + WordPress demo',
      allowAllOutbound: true,
    });
    webSg.addIngressRule(ec2.Peer.anyIpv4(), ec2.Port.tcp(80), 'Allow HTTP for ACME TLS challenge and redirect');
    webSg.addIngressRule(ec2.Peer.anyIpv4(), ec2.Port.tcp(443), 'Allow HTTPS traffic');

    const role = new iam.Role(this, 'DemoStoreInstanceRole', {
      assumedBy: new iam.ServicePrincipal('ec2.amazonaws.com'),
      managedPolicies: [
        iam.ManagedPolicy.fromAwsManagedPolicyName('AmazonSSMManagedInstanceCore'),
      ],
    });
    pluginZipAsset.grantRead(role);
    this.wpAdminSecret.grantRead(role);
    dbSecret.grantRead(role);

    this.elasticIp = new ec2.CfnEIP(this, 'DemoStoreEip', {
      domain: 'vpc',
    });

    // Wildcard DNS hostname resolving automatically to the Elastic IP (<ip-dashes>.sslip.io)
    const demoDomain = cdk.Fn.join('', [
      cdk.Fn.join('-', cdk.Fn.split('.', this.elasticIp.ref)),
      '.sslip.io',
    ]);
    const demoUrl = cdk.Fn.join('', ['https://', demoDomain]);

    const userData = ec2.UserData.forLinux();
    userData.addCommands(
      'set -euo pipefail',
      'exec > >(tee /var/log/nemipay-wp-init.log) 2>&1',
      'echo "[NemiPay Demo] Starting instance initialization..."',
      `EIP_ADDRESS="${this.elasticIp.ref}"`,
      `DEMO_DOMAIN="${demoDomain}"`,
      'if [ ! -f /swapfile ]; then fallocate -l 1G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile; fi',
      'dnf update -y -q',
      'dnf install -y -q docker unzip jq awscli',
      'systemctl enable docker',
      'systemctl start docker',
      'echo "[NemiPay Demo] Waiting for Elastic IP ${EIP_ADDRESS} association..."',
      'for i in $(seq 1 45); do ' +
        'IMDS_TOKEN=$(curl -sf -X PUT "http://169.254.169.254/latest/api/token" -H "X-aws-ec2-metadata-token-ttl-seconds: 60" || true); ' +
        'CUR_IP=$(curl -sf -H "X-aws-ec2-metadata-token: ${IMDS_TOKEN}" "http://169.254.169.254/latest/meta-data/public-ipv4" || true); ' +
        'if [ "${CUR_IP}" = "${EIP_ADDRESS}" ]; then echo "[NemiPay Demo] Elastic IP attached: ${CUR_IP}"; break; fi; ' +
        'sleep 2; ' +
      'done',
      'mkdir -p /opt/nemipay-wp/plugins /opt/nemipay-wp/db /opt/nemipay-wp/html /opt/nemipay-wp/caddy-data',
      `aws s3 cp "s3://${pluginZipAsset.s3BucketName}/${pluginZipAsset.s3ObjectKey}" /opt/nemipay-wp/nemipay-wordpress.zip --region ${this.region}`,
      'unzip -oq /opt/nemipay-wp/nemipay-wordpress.zip -d /opt/nemipay-wp/plugins',
      'chmod -R a+rX /opt/nemipay-wp/plugins',
      `WP_ADMIN_PASS=$(aws secretsmanager get-secret-value --secret-id "${this.wpAdminSecret.secretArn}" --region ${this.region} --query SecretString --output text | jq -r .password)`,
      `DB_PASS=$(aws secretsmanager get-secret-value --secret-id "${dbSecret.secretArn}" --region ${this.region} --query SecretString --output text | jq -r .password)`,
      'docker network create nemipay-wp-net || true',
      'docker pull mariadb:11',
      'docker pull wordpress:php8.2-apache',
      'docker pull wordpress:cli-php8.2',
      'docker pull caddy:2-alpine',
      'docker rm -f nemipay-caddy nemipay-wordpress nemipay-mariadb || true',
      'docker run -d --name nemipay-mariadb --restart unless-stopped --network nemipay-wp-net ' +
        '-e MARIADB_ROOT_PASSWORD="${DB_PASS}root" ' +
        '-e MARIADB_DATABASE=wordpress ' +
        '-e MARIADB_USER=wordpress ' +
        '-e MARIADB_PASSWORD="${DB_PASS}" ' +
        '-v /opt/nemipay-wp/db:/var/lib/mysql mariadb:11',
      'echo "[NemiPay Demo] Waiting for MariaDB..."',
      'for i in $(seq 1 40); do if docker exec nemipay-mariadb mariadb-admin ping -h 127.0.0.1 -uwordpress -p"${DB_PASS}" --silent; then break; fi; sleep 2; done',
      `cat <<'PHPCONF' > /opt/nemipay-wp/wp-extra.php
if (isset($_SERVER['HTTP_X_FORWARDED_PROTO']) && $_SERVER['HTTP_X_FORWARDED_PROTO'] === 'https') {
    $_SERVER['HTTPS'] = 'on';
}
PHPCONF`,
      'docker run -d --name nemipay-wordpress --restart unless-stopped --network nemipay-wp-net ' +
        '-e WORDPRESS_DB_HOST=nemipay-mariadb:3306 ' +
        '-e WORDPRESS_DB_USER=wordpress ' +
        '-e WORDPRESS_DB_PASSWORD="${DB_PASS}" ' +
        '-e WORDPRESS_DB_NAME=wordpress ' +
        '-v /opt/nemipay-wp/html:/var/www/html ' +
        'wordpress:php8.2-apache',
      'echo "[NemiPay Demo] Waiting for WordPress core files..."',
      'for i in $(seq 1 60); do if [ -f /opt/nemipay-wp/html/wp-config.php ] && [ -f /opt/nemipay-wp/html/wp-includes/version.php ]; then break; fi; sleep 2; done',
      'if ! grep -q "HTTP_X_FORWARDED_PROTO" /opt/nemipay-wp/html/wp-config.php; then ' +
        'python3 -c \'p="/opt/nemipay-wp/html/wp-config.php"; extra=open("/opt/nemipay-wp/wp-extra.php").read(); c=open(p).read(); c=c.replace("<?php", "<?php\\n"+extra, 1); open(p,"w").write(c)\'; ' +
        'fi',
      'rm -rf /opt/nemipay-wp/html/wp-content/plugins/nemipay-wordpress',
      'cp -a /opt/nemipay-wp/plugins/nemipay-wordpress /opt/nemipay-wp/html/wp-content/plugins/nemipay-wordpress',
      'chown -R 33:33 /opt/nemipay-wp/html/wp-content/plugins/nemipay-wordpress',
      'chmod -R u+rwX,go+rX /opt/nemipay-wp/html/wp-content/plugins/nemipay-wordpress',
      `cat <<'BOOTSH' > /opt/nemipay-wp/provision.sh
#!/bin/sh
set -eu
SITE_URL="$1"
ADMIN_PASS="$2"
if ! wp core is-installed --path=/var/www/html; then
  wp core install --path=/var/www/html --url="$SITE_URL" --title="NemiPay CoDi Demo Store" --admin_user="admin" --admin_password="$ADMIN_PASS" --admin_email="demo@nemipay.mx" --skip-email
fi
wp option update home "$SITE_URL" --path=/var/www/html
wp option update siteurl "$SITE_URL" --path=/var/www/html
wp rewrite structure '/%postname%/' --hard --path=/var/www/html
wp theme install storefront --activate --path=/var/www/html || true
wp plugin install woocommerce --activate --path=/var/www/html
wp plugin activate nemipay-wordpress --path=/var/www/html
wp wc tool run install_pages --user=admin --path=/var/www/html || true
wp option update woocommerce_currency "MXN" --path=/var/www/html
wp option update woocommerce_default_country "MX:CMX" --path=/var/www/html
wp option update woocommerce_custom_orders_table_enabled "yes" --path=/var/www/html
wp option update woocommerce_coming_soon "no" --path=/var/www/html
wp option update woocommerce_store_pages_only "no" --path=/var/www/html
if [ "$(wp post list --post_type=product --format=count --path=/var/www/html)" = "0" ]; then
  wp wc product create --name="Prueba CoDi 1 Centavo" --type="simple" --regular_price="0.01" --description="Producto oficial de prueba CoDi por $0.01 MXN." --status="publish" --user=admin --path=/var/www/html
  wp wc product create --name="Prueba CoDi 2 Centavos" --type="simple" --regular_price="0.02" --description="Producto oficial de prueba CoDi por $0.02 MXN." --status="publish" --user=admin --path=/var/www/html
  wp wc product create --name="Café Especialidad Oaxaca" --type="simple" --regular_price="150.00" --description="Café de altura tostado artesanal - Demo NemiPay CoDi." --status="publish" --user=admin --path=/var/www/html
fi
echo "NEMIPAY_DEMO_READY"
BOOTSH`,
      'chmod +x /opt/nemipay-wp/provision.sh',
      'docker run --rm --network nemipay-wp-net --user 33:33 ' +
        '-e WORDPRESS_DB_HOST=nemipay-mariadb:3306 ' +
        '-e WORDPRESS_DB_USER=wordpress ' +
        '-e WORDPRESS_DB_PASSWORD="${DB_PASS}" ' +
        '-e WORDPRESS_DB_NAME=wordpress ' +
        '-v /opt/nemipay-wp/html:/var/www/html ' +
        '-v /opt/nemipay-wp/provision.sh:/usr/local/bin/provision.sh:ro ' +
        'wordpress:cli-php8.2 /bin/sh /usr/local/bin/provision.sh "https://${DEMO_DOMAIN}" "${WP_ADMIN_PASS}"',
      `cat <<CADDYEOF > /opt/nemipay-wp/Caddyfile
\${DEMO_DOMAIN} {
    reverse_proxy nemipay-wordpress:80 {
        header_up X-Forwarded-Proto https
    }
}
CADDYEOF`,
      'docker run -d --name nemipay-caddy --restart unless-stopped --network nemipay-wp-net ' +
        '-p 80:80 -p 443:443 ' +
        '-v /opt/nemipay-wp/Caddyfile:/etc/caddy/Caddyfile:ro ' +
        '-v /opt/nemipay-wp/caddy-data:/data ' +
        'caddy:2-alpine',
      'echo "[NemiPay Demo] Provisioning completed successfully at https://${DEMO_DOMAIN}."',
    );

    this.instance = new ec2.Instance(this, 'DemoStoreInstance', {
      instanceName: `nemipay-demo-wp-${envName}`,
      vpc,
      vpcSubnets: { subnetType: ec2.SubnetType.PUBLIC },
      associatePublicIpAddress: true,
      instanceType: ec2.InstanceType.of(ec2.InstanceClass.T3, ec2.InstanceSize.SMALL),
      machineImage: ec2.MachineImage.latestAmazonLinux2023(),
      securityGroup: webSg,
      role,
      userData,
      requireImdsv2: true,
      blockDevices: [
        {
          deviceName: '/dev/xvda',
          volume: ec2.BlockDeviceVolume.ebs(20, {
            encrypted: true,
            volumeType: ec2.EbsDeviceVolumeType.GP3,
            deleteOnTermination: true,
          }),
        },
      ],
    });

    new ec2.CfnEIPAssociation(this, 'DemoStoreEipAssoc', {
      allocationId: this.elasticIp.attrAllocationId,
      instanceId: this.instance.instanceId,
    });

    new cdk.CfnOutput(this, 'DemoStoreUrl', {
      value: demoUrl,
      description: 'Public HTTPS URL of the WooCommerce + NemiPay demo store',
    });

    new cdk.CfnOutput(this, 'WpAdminUrl', {
      value: cdk.Fn.join('', [demoUrl, '/wp-admin']),
      description: 'WordPress Admin URL (username: admin)',
    });

    new cdk.CfnOutput(this, 'WpAdminSecretArn', {
      value: this.wpAdminSecret.secretArn,
      description: 'Secrets Manager ARN holding WordPress admin password',
    });

    new cdk.CfnOutput(this, 'Ec2InstanceId', {
      value: this.instance.instanceId,
    });

    new cdk.CfnOutput(this, 'ElasticIp', {
      value: this.elasticIp.ref,
    });
  }
}
