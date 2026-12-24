using System.Reflection;
using MemoryWell.Workers.Functions;
using Microsoft.Azure.Functions.Worker;

namespace MemoryWell.Workers.Tests;

public sealed class StorageQueueTriggerTests
{
    private static Dictionary<string, QueueTriggerAttribute> Triggers()
    {
        var assembly = typeof(QueueCadenceFunction).Assembly;
        var result = new Dictionary<string, QueueTriggerAttribute>(StringComparer.Ordinal);
        foreach (var type in assembly.GetTypes().Where(type => type.IsPublic && type.IsClass))
        {
            foreach (
                var method in type.GetMethods(
                    BindingFlags.Public | BindingFlags.Instance | BindingFlags.Static
                )
            )
            {
                var function = method.GetCustomAttribute<FunctionAttribute>();
                var trigger = method
                    .GetParameters()
                    .Select(parameter => parameter.GetCustomAttribute<QueueTriggerAttribute>())
                    .FirstOrDefault(attribute => attribute is not null);
                if (function is not null && trigger is not null)
                    result[function.Name] = trigger;
            }
        }
        return result;
    }

    [Fact]
    public void EveryLogicalQueueHasAnIsolatedStorageQueueTrigger()
    {
        var triggers = Triggers();

        Assert.Equal(8, triggers.Count);
        AssertQueue(triggers, "queue_cadence", "cadence");
        AssertQueue(triggers, "queue_transcription", "transcription");
        AssertQueue(triggers, "queue_memory_writer", "memory-writer");
        AssertQueue(triggers, "queue_memory_digest", "memory-digest");
        AssertQueue(triggers, "queue_guardian_review", "guardian-review");
        AssertQueue(triggers, "queue_owner_review", "owner-review");
        AssertQueue(triggers, "queue_alias_requested", "alias-requested");
        AssertQueue(triggers, "queue_alias_updated", "alias-updated");
        Assert.DoesNotContain("event_grid_dispatch", triggers.Keys);
    }

    [Fact]
    public void AssemblyHasNoServiceBusTriggers()
    {
        var assembly = typeof(QueueCadenceFunction).Assembly;
        var serviceBusType = assembly
            .GetReferencedAssemblies()
            .FirstOrDefault(name =>
                name.Name?.Contains("ServiceBus", StringComparison.OrdinalIgnoreCase) == true
            );
        Assert.Null(serviceBusType);
        Assert.DoesNotContain(assembly.GetTypes().SelectMany(type => type.GetMethods()), method =>
            method
                .GetParameters()
                .SelectMany(parameter => parameter.GetCustomAttributes())
                .Any(attribute =>
                    attribute.GetType().Name.Contains("ServiceBusTrigger", StringComparison.Ordinal)
                )
        );
    }

    private static void AssertQueue(
        Dictionary<string, QueueTriggerAttribute> triggers,
        string functionName,
        string queueName
    )
    {
        Assert.True(
            triggers.TryGetValue(functionName, out var trigger),
            $"Missing trigger {functionName}"
        );
        Assert.Equal(queueName, trigger!.QueueName);
        Assert.Equal("AzureWebJobsStorage", trigger.Connection);
    }
}
