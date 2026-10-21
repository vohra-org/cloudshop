resource "aws_ecs_task_definition" "database_init" {
  family                   = "${local.name}-database-init"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"

  cpu    = "256"
  memory = "512"

  execution_role_arn = aws_iam_role.execution.arn
  task_role_arn      = aws_iam_role.database_init.arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }

  container_definitions = jsonencode([
    {
      name      = var.image_tag
      image     = "${aws_ecr_repository.api.repository_url}:${var.image_tag}"
      essential = true

      command = ["python", "init_db.py"]

      environment = [
        {
          name  = "AWS_REGION"
          value = var.aws_region
        },
        {
          name  = "DB_HOST"
          value = aws_db_instance.main.address
        },
        {
          name  = "DB_NAME"
          value = aws_db_instance.main.db_name
        },
        {
          name  = "MASTER_SECRET_ARN"
          value = aws_db_instance.main.master_user_secret[0].secret_arn
        },
        {
          name  = "APP_SECRET_ARN"
          value = aws_secretsmanager_secret.application_database.arn
        },
        {
          name  = "DISPATCHER_SECRET_ARN"
          value = aws_secretsmanager_secret.dispatcher_database.arn
        },
        {
          name  = "WORKER_SECRET_ARN"
          value = aws_secretsmanager_secret.worker_database.arn
        }
      ]

      logConfiguration = {
        logDriver = "awslogs"

        options = {
          awslogs-group         = aws_cloudwatch_log_group.api.name
          awslogs-region        = var.aws_region
          awslogs-stream-prefix = "database-init"
        }
      }
    }
  ])
}