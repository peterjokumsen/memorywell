import { ResourceGroupInputs } from './_types.bicep'

param inputs ResourceGroupInputs
param appInsightsId string

resource workbook 'Microsoft.Insights/workbooks@2022-04-01' = {
  name: guid('workbook-${inputs.global.baseName}-${inputs.global.environment}')
  location: inputs.global.location
  tags: inputs.tags
  kind: 'shared'
  properties: {
    displayName: 'MemoryWell Observability'
    serializedData: loadTextContent('workbook.json')
    sourceId: appInsightsId
    category: 'workbook'
  }
}

output id string = workbook.id
