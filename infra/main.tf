locals {
  tags = {
    project      = "harmony-mcp-demo"
    owner        = "reza"
    delete-after = var.delete_after
  }
  dns_label = "harmony-demo-${random_string.suffix.result}"
}

# A short random part keeps the DNS name unique: harmony-demo-xxxxxx.westeurope.cloudapp.azure.com
resource "random_string" "suffix" {
  length  = 6
  upper   = false
  special = false
}

resource "azurerm_resource_group" "demo" {
  name     = "rg-harmony-demo-weu"
  location = var.location
  tags     = local.tags
}

# --- Network: one VNet, one subnet, one firewall (NSG) ------------------------------------

resource "azurerm_virtual_network" "demo" {
  name                = "vnet-harmony-demo-weu"
  location            = azurerm_resource_group.demo.location
  resource_group_name = azurerm_resource_group.demo.name
  address_space       = ["10.20.0.0/16"]
  tags                = local.tags
}

resource "azurerm_subnet" "demo" {
  name                 = "snet-standin"
  resource_group_name  = azurerm_resource_group.demo.name
  virtual_network_name = azurerm_virtual_network.demo.name
  address_prefixes     = ["10.20.1.0/24"]
}

resource "azurerm_network_security_group" "demo" {
  name                = "nsg-harmony-demo-weu"
  location            = azurerm_resource_group.demo.location
  resource_group_name = azurerm_resource_group.demo.name
  tags                = local.tags

  # HTTPS for the stand-in, and HTTP so Let's Encrypt can check the name (Caddy then
  # redirects every other HTTP request to HTTPS).
  security_rule {
    name                       = "allow-https"
    priority                   = 100
    direction                  = "Inbound"
    access                     = "Allow"
    protocol                   = "Tcp"
    source_port_range          = "*"
    destination_port_range     = "443"
    source_address_prefix      = "*"
    destination_address_prefix = "*"
  }

  security_rule {
    name                       = "allow-http"
    priority                   = 110
    direction                  = "Inbound"
    access                     = "Allow"
    protocol                   = "Tcp"
    source_port_range          = "*"
    destination_port_range     = "80"
    source_address_prefix      = "*"
    destination_address_prefix = "*"
  }

  # SSH only from one address. Everything else inbound is denied by Azure's default rules.
  security_rule {
    name                       = "allow-ssh-from-my-ip"
    priority                   = 120
    direction                  = "Inbound"
    access                     = "Allow"
    protocol                   = "Tcp"
    source_port_range          = "*"
    destination_port_range     = "22"
    source_address_prefix      = "${var.ssh_allowed_ip}/32"
    destination_address_prefix = "*"
  }
}

resource "azurerm_subnet_network_security_group_association" "demo" {
  subnet_id                 = azurerm_subnet.demo.id
  network_security_group_id = azurerm_network_security_group.demo.id
}

# Standard, static, with a DNS name: the address survives a VM stop/start.
resource "azurerm_public_ip" "demo" {
  name                = "pip-harmony-demo-weu"
  location            = azurerm_resource_group.demo.location
  resource_group_name = azurerm_resource_group.demo.name
  sku                 = "Standard"
  allocation_method   = "Static"
  domain_name_label   = local.dns_label
  tags                = local.tags
}

resource "azurerm_network_interface" "demo" {
  name                = "nic-harmony-demo-weu"
  location            = azurerm_resource_group.demo.location
  resource_group_name = azurerm_resource_group.demo.name
  tags                = local.tags

  ip_configuration {
    name                          = "primary"
    subnet_id                     = azurerm_subnet.demo.id
    private_ip_address_allocation = "Dynamic"
    public_ip_address_id          = azurerm_public_ip.demo.id
  }
}
