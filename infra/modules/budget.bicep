targetScope = 'subscription'

param name string
param amount int = 50
param contactEmails array = []
param contactRoles array = []
// Actual and forecasted notification percentages; budgets are alerts, not caps.
param thresholds array = [50, 80, 100]
param forecastThresholds array = [100]
// Azure rejects a monthly budget whose start date is before the current month.
param startDate string = utcNow('yyyy-MM-01T00:00:00Z')

// A notification needs at least one recipient (email, role or group);
// Azure rejects the whole budget deployment otherwise.
var hasRecipients = !empty(contactEmails) || !empty(contactRoles)

var actualNotifications = reduce(
  thresholds,
  {},
  (acc, threshold) =>
    union(acc, {
      'Actual_GreaterThan_${threshold}': {
        enabled: true
        operator: 'GreaterThan'
        threshold: threshold
        contactEmails: contactEmails
        contactRoles: contactRoles
      }
    })
)

var forecastNotifications = reduce(
  forecastThresholds,
  {},
  (acc, threshold) =>
    union(acc, {
      'Forecasted_GreaterThan_${threshold}': {
        enabled: true
        operator: 'GreaterThan'
        threshold: threshold
        thresholdType: 'Forecasted'
        contactEmails: contactEmails
        contactRoles: contactRoles
      }
    })
)

resource budget 'Microsoft.Consumption/budgets@2023-05-01' = {
  name: name
  properties: {
    category: 'Cost'
    amount: amount
    timeGrain: 'Monthly'
    timePeriod: {
      startDate: startDate
    }
    notifications: hasRecipients ? union(actualNotifications, forecastNotifications) : {}
  }
}
output name string = budget.name
