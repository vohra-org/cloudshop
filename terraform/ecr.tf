resource "aws_ecr_repository" "api" {
  name = "${local.name}-api"

  encryption_configuration {
    encryption_type = "AES256"
  }

  tags = {
    Name = "${local.name}-api"
  }
}