resource "aws_db_subnet_group" "main" {
  name = "${local.name}-database-subnets"

  subnet_ids = [
    for subnet in aws_subnet.database : subnet.id
  ]

  tags = {
    Name = "${local.name}-database-subnets"
  }
}

resource "aws_db_instance" "main" {
  identifier = "${local.name}-postgres"

  engine         = "postgres"
  instance_class = "db.t4g.micro"

  allocated_storage = 20
  storage_type      = "gp3"
  storage_encrypted = true

  db_name  = "cloudshop"
  username = "cloudshop_admin"

  manage_master_user_password = true

  db_subnet_group_name   = aws_db_subnet_group.main.name
  vpc_security_group_ids = [aws_security_group.database.id]

  publicly_accessible = false
  multi_az            = false

  backup_retention_period = 1

  deletion_protection = true
  skip_final_snapshot = false

  final_snapshot_identifier = "${local.name}-postgres-final"

  tags = {
    Name = "${local.name}-postgres"
  }
}