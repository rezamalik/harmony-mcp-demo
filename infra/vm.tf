# The stand-in's demo login on the VM: generated here, never typed or committed.
# It is also stored in the local terraform.tfstate, which is why that file is git-ignored.
resource "random_string" "standin_username" {
  length  = 8
  upper   = false
  special = false
}

resource "random_password" "standin_password" {
  length  = 32
  special = false # letters and digits only: safe in an env file without quoting
}

locals {
  standin_username = "demo-${random_string.standin_username.result}"
  fqdn             = azurerm_public_ip.demo.fqdn

  cloud_init = templatefile("${path.module}/cloud-init.yaml.tftpl", {
    fqdn             = local.fqdn
    standin_image    = var.standin_image
    standin_username = local.standin_username
    standin_password = random_password.standin_password.result
  })
}

resource "azurerm_linux_virtual_machine" "standin" {
  name                  = "vm-harmony-demo-weu"
  computer_name         = "harmony-demo"
  location              = azurerm_resource_group.demo.location
  resource_group_name   = azurerm_resource_group.demo.name
  size                  = var.vm_size
  network_interface_ids = [azurerm_network_interface.demo.id]
  tags                  = local.tags

  # SSH key only; password login is switched off.
  admin_username                  = var.admin_username
  disable_password_authentication = true
  admin_ssh_key {
    username   = var.admin_username
    public_key = file(pathexpand(var.ssh_public_key_path))
  }

  # Trusted Launch: Secure Boot and a virtual TPM.
  secure_boot_enabled = true
  vtpm_enabled        = true

  os_disk {
    caching              = "ReadWrite"
    storage_account_type = "StandardSSD_LRS"
  }

  source_image_reference {
    publisher = "Canonical"
    offer     = "ubuntu-24_04-lts"
    sku       = "server"
    version   = "latest"
  }

  # Serial console and boot screenshots in the portal, stored by Azure (no storage account).
  boot_diagnostics {}

  custom_data = base64encode(local.cloud_init)
}
