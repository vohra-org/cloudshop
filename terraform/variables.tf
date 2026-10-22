variable "aws_region" {
  description = "AWS region for the project"
  type        = string
  default     = "us-west-2"
}

variable "project_name" {
  description = "Prefix for resource names"
  type        = string
  default     = "cloudshop"
}

variable "environment" {
  description = "Deployment environment"
  type        = string
  default     = "dev"
}

variable "vpc_cidr" {
  description = "VPC IPv4 address range"
  type        = string
  default     = "10.20.0.0/16"
}

variable "image_tag" {
  description = "Existing image tag in the ECR repository"
  type        = string
  default     = "v1"
}

variable "ecr_repository_url" {
  description = "ECR Repository Name"
  type        = string
}