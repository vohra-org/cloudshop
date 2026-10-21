output "vpc_id" {
  value = aws_vpc.main.id
}

output "public_subnet_ids" {
  value = {
    for key, subnet in aws_subnet.public : key => subnet.id
  }
}

output "application_subnet_ids" {
  value = {
    for key, subnet in aws_subnet.application : key => subnet.id
  }
}

output "database_subnet_ids" {
  value = {
    for key, subnet in aws_subnet.database : key => subnet.id
  }
}

output "nat_gateway_id" {
  value = aws_nat_gateway.main.id
}

output "ecr_repository_url" {
  description = "Repository URL used to tag and push the API image"
  value       = aws_ecr_repository.api.repository_url
}

output "application_url" {
  value = "http://${aws_lb.main.dns_name}"
}

output "ecs_cluster_name" {
  value = aws_ecs_cluster.main.name
}

output "ecs_service_name" {
  value = aws_ecs_service.api.name
}

output "database_address" {
  description = "Private PostgreSQL hostname"
  value       = aws_db_instance.main.address
}

output "database_identifier" {
  value = aws_db_instance.main.identifier
}

output "database_master_secret_arn" {
  description = "ARN of the RDS-managed administrative credential secret"
  value       = aws_db_instance.main.master_user_secret[0].secret_arn
}

output "frontend_url" {
  value = "https://${aws_cloudfront_distribution.main.domain_name}"
}

output "cloudfront_distribution_id" {
  value = aws_cloudfront_distribution.main.id
}

output "cognito_user_pool_id" {
  value = aws_cognito_user_pool.main.id
}

output "cognito_client_id" {
  value = aws_cognito_user_pool_client.frontend.id
}

output "cognito_domain" {
  value = "https://${aws_cognito_user_pool_domain.main.domain}.auth.${var.aws_region}.amazoncognito.com"
}

output "auth_config_url" {
  value = "https://${aws_cloudfront_distribution.main.domain_name}/auth-config.json"
}

output "orders_queue_url" {
  value = aws_sqs_queue.orders.url
}

output "orders_dlq_url" {
  value = aws_sqs_queue.orders_dlq.url
}