terraform {
  backend "s3" {
    bucket       = "cloudshop-remote-state"
    key          = "dev/terraform.tfstate"
    region       = "us-west-2"
    encrypt      = true
    use_lockfile = true
  }
}