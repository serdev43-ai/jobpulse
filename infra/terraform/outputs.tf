output "neon_connection_uri" {
  description = "Owner connection string of the demo database (sensitive)."
  value       = var.enable_neon ? neon_project.demo[0].connection_uri : null
  sensitive   = true
}

output "neon_reader_password" {
  description = "Password of the read-only demo role (sensitive)."
  value       = var.enable_neon ? neon_role.reader[0].password : null
  sensitive   = true
}

output "neon_host" {
  description = "Demo database host."
  value       = var.enable_neon ? neon_project.demo[0].database_host : null
}
