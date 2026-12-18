targetScope = 'subscription'

param name string
param amount int = 50
param contactEmails array = []
param contactRoles array = []
// Azure rejects a monthly budget whose start date is before the current month.
param startDate string = utcNow('yyyy-MM-01T00:00:00Z')

// A notification needs at least one recipient (email, role or group);
// Azure rejects the whole budget deployment otherwise.
var hasRecipients = !empty(contactEmails) || !empty(contactRoles)

resource budget 'Microsoft.Consumption/budgets@2023-05-01' = {
  name: name
  properties: {
    category: 'Cost'
    amount: amount
    timeGrain: 'Monthly'
    timePeriod: {
      startDate: startDate
    }
    notifications: hasRecipients
      ? {
          Actual_GreaterThan_80: {
            enabled: true
            operator: 'GreaterThan'
            threshold: 80
            contactEmails: contactEmails
            contactRoles: contactRoles
          }
          Actual_GreaterThan_100: {
            enabled: true
            operator: 'GreaterThan'
            threshold: 100
            contactEmails: contactEmails
            contactRoles: contactRoles
          }
        }
      : {}
  }
}
