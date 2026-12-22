terraform {
  required_version = ">= 1.6.0"

  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 3.90"
    }
    # Used only for the VM resource itself (Microsoft.Compute/virtualMachines),
    # so the steady-state (snapshot-restored) OS disk can be attached directly
    # via storageProfile.osDisk.managedDisk.id -- azurerm_linux_virtual_machine
    # does not expose this (see main.tf for details).
    azapi = {
      source  = "Azure/azapi"
      version = "~> 1.13"
    }
  }

  # Remote state so Terraform state isn't lost between CI runs (DEMO-01.2
  # acceptance criteria). Backend config values (storage account, container,
  # key) are supplied at `terraform init` time via -backend-config, so this
  # stays environment-agnostic and contains no secrets/identifiers.
  backend "azurerm" {}
}

provider "azurerm" {
  features {}
}

# NOTE: the azapi provider's own retry controls (`maximum_busy_retry_attempts`
# at the provider level, the `retry` block at the resource level) both
# require azapi >= 2.3 -- confirmed unsupported against this module's pinned
# `~> 1.13` ("Unsupported argument") via `terraform validate`. Not bumping
# that constraint here without the ability to regression-test a 1.x -> 2.x
# provider major-version jump against a real Azure subscription. See
# azapi_resource.demo_vm's own comment in main.tf, and demo-create.yml's
# `terraform apply` step, for how the transient-Azure-control-plane-error
# class this would otherwise have covered is instead handled (a retry loop
# one layer up, around the whole `terraform apply` invocation, which also
# covers every other resource in this module, not just the VM).
