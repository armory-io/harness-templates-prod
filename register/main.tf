# Registers every Git-backed template file under .harness/templates in the target account.
# One resource per (identifier, version). Stable is NOT managed here (scripts/set_stable.sh does that).
# [Verify] (open item 7): harness_platform_template git import args, and how an in-place change to an
# existing version file is re-synced (this apply must be a no-op diff for unchanged files).
terraform {
  required_providers {
    harness = {
      source  = "harness/harness"
      version = "~> 0.38"
    }
  }
}

variable "account_id" { type = string }
variable "api_key" {
  type      = string
  sensitive = true
}
variable "org_id" {
  type        = string
  default     = ""
  description = "Org identifier for org-scope templates; empty means account scope"
}
variable "repo" { type = string }
variable "connector_ref" { type = string }
variable "branch" {
  type    = string
  default = "main"
}

provider "harness" {
  endpoint         = "https://app.harness.io/gateway"
  account_id       = var.account_id
  platform_api_key = var.api_key
}

locals {
  root  = "${path.module}/../.harness/templates/account"
  files = fileset(local.root, "*/*/*.yaml")
  templates = {
    for f in local.files : trimsuffix(basename(f), ".yaml") => {
      path       = ".harness/templates/account/${f}"
      identifier = regex("^(.+)_v[0-9]+\\.[0-9]+$", trimsuffix(basename(f), ".yaml"))[0]
      version    = regex("_(v[0-9]+\\.[0-9]+)$", trimsuffix(basename(f), ".yaml"))[0]
    }
  }
}

resource "harness_platform_template" "this" {
  for_each   = local.templates
  identifier = each.value.identifier
  org_id     = var.org_id != "" ? var.org_id : null
  name       = each.value.identifier
  version    = each.value.version

  git_import_details {
    branch_name     = var.branch
    connector_ref   = var.connector_ref
    file_path       = each.value.path
    repo_name       = var.repo
    is_force_import = true
  }
  template_import_request {
    template_name        = each.value.identifier
    template_version     = each.value.version
    template_description = "Imported from ${var.repo}@${var.branch}"
  }

  lifecycle {
    ignore_changes = [is_stable, git_import_details]
  }
}
