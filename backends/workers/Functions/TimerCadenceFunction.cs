using MemoryWell.Core.Events;
using Microsoft.Azure.Functions.Worker;
using Microsoft.Extensions.Logging;

namespace MemoryWell.Workers.Functions;

public sealed class TimerCadenceFunction(
    CadenceEventService cadenceEvents,
    ILogger<TimerCadenceFunction> logger
)
{
    [Function("timer_cadence")]
    public async Task Run(
        [TimerTrigger("0 0 8 * * *", RunOnStartup = false)] TimerInfo timer,
        CancellationToken cancellationToken
    )
    {
        var emitted = await cadenceEvents.EmitDueAsync(null, cancellationToken);
        if (logger.IsEnabled(LogLevel.Information))
        {
            logger.LogInformation(
                "cadence sweep tick: past_due={PastDue} emitted={Emitted}",
                timer.IsPastDue,
                emitted.Count
            );
        }
    }
}
