variable "netsentinel_db_instance_class" {
  description = "Classe d'instance RDS PostgreSQL (vérifier disponibilité et tarif en eu-west-3)."
  type        = string
  default     = "db.t4g.micro"
}

variable "netsentinel_db_allocated_storage" {
  description = "Taille allouée en Gio."
  type        = number
  default     = 20
}

data "aws_availability_zones" "netsentinel_available" {
  state = "available"
}

resource "aws_vpc" "netsentinel" {
  cidr_block           = "10.83.0.0/16"
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = { Name = "netsentinel-private-vpc" }
}

resource "aws_subnet" "netsentinel_private_a" {
  vpc_id                  = aws_vpc.netsentinel.id
  cidr_block              = "10.83.1.0/24"
  availability_zone       = data.aws_availability_zones.netsentinel_available.names[0]
  map_public_ip_on_launch = false
  tags                    = { Name = "netsentinel-private-a" }
}

resource "aws_subnet" "netsentinel_private_b" {
  vpc_id                  = aws_vpc.netsentinel.id
  cidr_block              = "10.83.2.0/24"
  availability_zone       = data.aws_availability_zones.netsentinel_available.names[1]
  map_public_ip_on_launch = false
  tags                    = { Name = "netsentinel-private-b" }
}

resource "aws_db_subnet_group" "netsentinel" {
  name       = "netsentinel-rds-subnets"
  subnet_ids = [aws_subnet.netsentinel_private_a.id, aws_subnet.netsentinel_private_b.id]
  tags       = { Name = "netsentinel-rds-subnets" }
}

resource "aws_security_group" "netsentinel_lambda" {
  name        = "netsentinel-lambda-sg"
  description = "Lambda ingestion et migration: trafic sortant uniquement"
  vpc_id      = aws_vpc.netsentinel.id
  tags        = { Name = "netsentinel-lambda-sg" }
}

resource "aws_vpc_security_group_egress_rule" "netsentinel_lambda_egress" {
  security_group_id = aws_security_group.netsentinel_lambda.id
  ip_protocol       = "-1"
  cidr_ipv4         = "0.0.0.0/0"
}

resource "aws_security_group" "netsentinel_db" {
  name        = "netsentinel-rds-sg"
  description = "RDS PostgreSQL accessible seulement depuis Lambda"
  vpc_id      = aws_vpc.netsentinel.id
  tags        = { Name = "netsentinel-rds-sg" }
}

resource "aws_vpc_security_group_ingress_rule" "netsentinel_db_from_lambda" {
  security_group_id            = aws_security_group.netsentinel_db.id
  referenced_security_group_id = aws_security_group.netsentinel_lambda.id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
  description                  = "PostgreSQL uniquement depuis la Lambda"
}

resource "aws_security_group" "netsentinel_secrets_endpoint" {
  name        = "netsentinel-secrets-endpoint-sg"
  description = "Secrets Manager PrivateLink accessible depuis Lambda"
  vpc_id      = aws_vpc.netsentinel.id
  tags        = { Name = "netsentinel-secrets-endpoint-sg" }
}

resource "aws_vpc_security_group_ingress_rule" "netsentinel_secrets_from_lambda" {
  security_group_id            = aws_security_group.netsentinel_secrets_endpoint.id
  referenced_security_group_id = aws_security_group.netsentinel_lambda.id
  ip_protocol                  = "tcp"
  from_port                    = 443
  to_port                      = 443
  description                  = "HTTPS Secrets Manager depuis Lambda"
}




resource "aws_vpc_endpoint" "netsentinel_secrets" {
  vpc_id              = aws_vpc.netsentinel.id
  service_name        = "com.amazonaws.eu-west-3.secretsmanager"
  vpc_endpoint_type   = "Interface"
  private_dns_enabled = true
  subnet_ids          = [aws_subnet.netsentinel_private_a.id]
  security_group_ids  = [aws_security_group.netsentinel_secrets_endpoint.id]
  tags                = { Name = "netsentinel-secrets-endpoint" }
}

resource "aws_db_instance" "netsentinel_postgres" {
  identifier                  = "netsentinel-postgresql"
  engine                      = "postgres"
  instance_class              = var.netsentinel_db_instance_class
  allocated_storage           = var.netsentinel_db_allocated_storage
  storage_type                = "gp3"
  storage_encrypted           = true
  db_name                     = "netsentinel"
  username                    = "netsentinel_admin"
  manage_master_user_password = true
  port                        = 5432
  publicly_accessible         = false
  multi_az                    = false
  db_subnet_group_name        = aws_db_subnet_group.netsentinel.name
  vpc_security_group_ids      = [aws_security_group.netsentinel_db.id]
  backup_retention_period     = 1
  auto_minor_version_upgrade  = true
  deletion_protection         = false # Labo : activer en production.
  skip_final_snapshot         = true  # Labo : choisir snapshot en production.
  apply_immediately           = true
  tags                        = { Name = "netsentinel-postgresql" }
}

output "netsentinel_rds_endpoint" {
  value       = aws_db_instance.netsentinel_postgres.endpoint
  description = "Endpoint PostgreSQL privé (inaccessible directement depuis WSL)."
}

output "netsentinel_rds_secret_arn" {
  value       = aws_db_instance.netsentinel_postgres.master_user_secret[0].secret_arn
  description = "ARN du secret géré par RDS (pas sa valeur)."
}
