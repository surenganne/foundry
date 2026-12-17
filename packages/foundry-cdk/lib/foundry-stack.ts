import { Stack, StackProps } from 'aws-cdk-lib';
import { Construct } from 'constructs';
import { Network } from './network';
import { Database } from './database';
import { Cache } from './cache';
import { Service } from './service';
import { DeployMode, Backend } from './deploy-mode';

export interface FoundryStackProps extends StackProps {
  /** Front-door topology. Defaults to `alb` at the entrypoint. */
  readonly deployMode: DeployMode;
  /** Application backend; defaults to `legacy` (single Next.js container). */
  readonly backend?: Backend;
  readonly acmCertificateArn: string;
  readonly customDomain: string;
  readonly superAdminEmail: string;
  readonly superAdminPasswordHash: string;
  readonly nextAuthSecret: string;
}

export class FoundryStack extends Stack {
  constructor(scope: Construct, id: string, props: FoundryStackProps) {
    super(scope, id, props);
    this.templateOptions.description =
      'Foundry - ECS/ALB/Aurora Serverless v2 stack';

    const network = new Network(this, 'Network', {});

    const database = new Database(this, 'Database', {
      networkStack: network,
      superAdminEmail: props.superAdminEmail,
      superAdminPasswordHash: props.superAdminPasswordHash,
      nextAuthSecret: props.nextAuthSecret,
    });

    const cache = new Cache(this, 'Cache', { networkStack: network });

    new Service(this, 'Service', {
      vpc: network.vpc,
      networkStack: network,
      database,
      cache,
      deployMode: props.deployMode,
      backend: props.backend,
      acmCertificateArn: props.acmCertificateArn,
      customDomain: props.customDomain,
    });
  }
}
