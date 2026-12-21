using Microsoft.Azure.Functions.Worker;
using Microsoft.Extensions.Logging;

namespace MemoryWell.Functions.Functions;

public sealed class TimerCadenceFunction(ILogger<TimerCadenceFunction> logger)
{
    [Function("timer_cadence")]
    public void Run([TimerTrigger("0 0 8 * * *", RunOnStartup = false)] TimerInfo timer)
    {
        if (logger.IsEnabled(LogLevel.Information))
            logger.LogInformation("cadence sweep tick: past_due={PastDue}", timer.IsPastDue);
    }
}
