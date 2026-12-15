# After the FIRST bootstrap apply (which uses local state because the bucket does not exist yet), move
# the bootstrap's own state into the bucket so the AWS setup can be managed from any machine:
#
#   cp backend.tf.example backend.tf
#   terraform init -migrate-state \
#     -backend-config="bucket=<state bucket>" \
#     -backend-config="key=bootstrap/terraform.tfstate" \
#     -backend-config="region=<region>" \
#     -backend-config="dynamodb_table=<lock table>" \
#     -backend-config="encrypt=true"
#
# Then commit backend.tf. On another machine: terraform init with the same -backend-config flags.
terraform {
  backend "s3" {}
}
