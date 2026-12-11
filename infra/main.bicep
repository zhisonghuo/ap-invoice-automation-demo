/* AP invoice automation demo: Azure resources.
   - Azure AI Document Intelligence (F0, free tier) reads the invoice PDFs.
   - Flex Consumption Function App (Python) hosts the rules engine.
   - A storage account holds the Function App's code package and runtime state.
   - No Application Insights: the demo does not need monitoring (decided 2026-12-11).
   - A monthly budget alert on the resource group.
   Based on the Microsoft quickstart "function-app-flex-managed-identities":
   the app reaches its storage with a managed identity, so no storage keys are used. */

@description('Region for all resources.')
param location string = resourceGroup().location

@description('Python version for the Function App.')
param pythonVersion string = '3.13'

@description('Short unique token used in resource names.')
@minLength(3)
param resourceToken string = toLower(uniqueString(subscription().id, resourceGroup().id))

@description('Monthly budget for this resource group, in the billing currency.')
param budgetAmount int = 5

@description('First day of the current month (yyyy-MM-01). deploy.ps1 sets it.')
param budgetStartDate string

@description('Email addresses for the budget alert. deploy.ps1 sets it from the private .env file.')
param alertEmails array

var tags = {
  project: 'ap-invoice-demo'
  purpose: 'portfolio-demo'
  data: 'synthetic'
}
var appName = 'func-apdemo-${resourceToken}'
var deploymentContainerName = 'app-package-${take(resourceToken, 7)}'

// Built-in role IDs
var storageBlobDataOwnerRoleId = 'b7e6dc6d-f1e8-4753-8033-0f276bb0955b'
var storageQueueDataContributorRoleId = '974c5e8b-45b9-4653-ba55-5f855dd0fb88'
var storageTableDataContributorRoleId = '0a9a7e1f-b9d0-4cc4-a60d-0319b160aaa3'

// ---------- Document Intelligence ----------
resource documentIntelligence 'Microsoft.CognitiveServices/accounts@2024-10-01' = {
  name: 'di-apdemo-${resourceToken}'
  location: location
  tags: tags
  kind: 'FormRecognizer'
  sku: { name: 'F0' }
  properties: {
    customSubDomainName: 'di-apdemo-${resourceToken}'
    publicNetworkAccess: 'Enabled'
  }
}

// ---------- Storage (managed identity only, no shared keys) ----------
resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: 'stapdemo${resourceToken}'
  location: location
  tags: tags
  kind: 'StorageV2'
  sku: { name: 'Standard_LRS' }
  properties: {
    accessTier: 'Hot'
    allowBlobPublicAccess: false
    allowSharedKeyAccess: false
    minimumTlsVersion: 'TLS1_2'
    networkAcls: { bypass: 'AzureServices', defaultAction: 'Allow' }
    publicNetworkAccess: 'Enabled'
  }
  resource blobServices 'blobServices' = {
    name: 'default'
    resource deploymentContainer 'containers' = {
      name: deploymentContainerName
      properties: { publicAccess: 'None' }
    }
  }
}

resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-apdemo-${resourceToken}'
  location: location
  tags: tags
}

resource blobOwner 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storage.id, identity.id, storageBlobDataOwnerRoleId)
  scope: storage
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', storageBlobDataOwnerRoleId)
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

resource queueContributor 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storage.id, identity.id, storageQueueDataContributorRoleId)
  scope: storage
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', storageQueueDataContributorRoleId)
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

resource tableContributor 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storage.id, identity.id, storageTableDataContributorRoleId)
  scope: storage
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', storageTableDataContributorRoleId)
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

// ---------- Function App (Flex Consumption) ----------
resource plan 'Microsoft.Web/serverfarms@2024-04-01' = {
  name: 'plan-apdemo-${resourceToken}'
  location: location
  tags: tags
  kind: 'functionapp'
  sku: { tier: 'FlexConsumption', name: 'FC1' }
  properties: { reserved: true }
}

resource functionApp 'Microsoft.Web/sites@2024-04-01' = {
  name: appName
  location: location
  tags: tags
  kind: 'functionapp,linux'
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identity.id}': {} }
  }
  properties: {
    serverFarmId: plan.id
    httpsOnly: true
    siteConfig: { minTlsVersion: '1.2' }
    functionAppConfig: {
      deployment: {
        storage: {
          type: 'blobContainer'
          value: '${storage.properties.primaryEndpoints.blob}${deploymentContainerName}'
          authentication: {
            type: 'UserAssignedIdentity'
            userAssignedIdentityResourceId: identity.id
          }
        }
      }
      scaleAndConcurrency: {
        maximumInstanceCount: 40
        instanceMemoryMB: 2048
      }
      runtime: { name: 'python', version: pythonVersion }
    }
  }
  resource appSettings 'config' = {
    name: 'appsettings'
    properties: {
      AzureWebJobsStorage__accountName: storage.name
      AzureWebJobsStorage__credential: 'managedidentity'
      AzureWebJobsStorage__clientId: identity.properties.clientId  // public-check: ignore (reference to the managed identity, not a secret)
    }
  }
}

// ---------- Budget alert ----------
resource budget 'Microsoft.Consumption/budgets@2023-11-01' = {
  name: 'budget-apdemo'
  properties: {
    category: 'Cost'
    amount: budgetAmount
    timeGrain: 'Monthly'
    timePeriod: { startDate: budgetStartDate }
    notifications: {
      actual50: {
        enabled: true
        operator: 'GreaterThan'
        threshold: 50
        thresholdType: 'Actual'
        contactEmails: alertEmails
      }
      forecast100: {
        enabled: true
        operator: 'GreaterThan'
        threshold: 100
        thresholdType: 'Forecasted'
        contactEmails: alertEmails
      }
    }
  }
}

output documentIntelligenceName string = documentIntelligence.name
output documentIntelligenceEndpoint string = documentIntelligence.properties.endpoint
output functionAppName string = functionApp.name
output functionAppUrl string = 'https://${functionApp.properties.defaultHostName}'
