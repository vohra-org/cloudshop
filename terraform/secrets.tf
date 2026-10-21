resource "aws_secretsmanager_secret" "application_database" {
  name = "${local.name}/database/application"

  description = "Credentials for the CloudShop database application user"
}

resource "aws_secretsmanager_secret" "dispatcher_database" {
  name = "${local.name}/database/dispatcher"
}

resource "aws_secretsmanager_secret" "worker_database" {
  name = "${local.name}/database/worker"
}