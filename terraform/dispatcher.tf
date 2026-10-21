resource "aws_cloudwatch_log_group" "dispatcher" {
  name              = "/ecs/${local.name}-dispatcher"
  retention_in_days = 7
}

resource "aws_ecs_task_definition" "dispatcher" {
  family                   = "${local.name}-dispatcher"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"

  cpu    = "256"
  memory = "512"

  execution_role_arn = aws_iam_role.execution.arn
  task_role_arn      = aws_iam_role.dispatcher.arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }

  container_definitions = jsonencode([
    {
      name      = "dispatcher"
      image     = "${aws_ecr_repository.api.repository_url}:${var.image_tag}"
      essential = true

      command     = ["python", "dispatcher.py"]
      stopTimeout = 60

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
          name  = "DB_SECRET_ARN"
          value = aws_secretsmanager_secret.dispatcher_database.arn
        },
        {
          name  = "ORDERS_QUEUE_URL"
          value = aws_sqs_queue.orders.url
        }
      ]

      logConfiguration = {
        logDriver = "awslogs"

        options = {
          awslogs-group         = aws_cloudwatch_log_group.dispatcher.name
          awslogs-region        = var.aws_region
          awslogs-stream-prefix = "dispatcher"
        }
      }
    }
  ])
}

resource "aws_ecs_service" "dispatcher" {
  name            = "${local.name}-dispatcher-service"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.dispatcher.arn

  launch_type   = "FARGATE"
  desired_count = 1

  wait_for_steady_state = true

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  network_configuration {
    subnets = [
      aws_subnet.application["az1"].id,
      aws_subnet.application["az2"].id
    ]

    security_groups  = [aws_security_group.ecs.id]
    assign_public_ip = false
  }

  depends_on = [
    aws_iam_role_policy_attachment.execution,
    aws_iam_role_policy.dispatcher,
    aws_security_group.database,
    aws_nat_gateway.main,
    aws_route_table_association.application,
    aws_route_table_association.public
  ]
}