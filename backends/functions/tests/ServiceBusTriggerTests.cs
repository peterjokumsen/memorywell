using System.Reflection;
using MemoryWell.Functions.Functions;
using Microsoft.Azure.Functions.Worker;

namespace MemoryWell.Functions.Tests;

public sealed class ServiceBusTriggerTests
{
    private static Dictionary<string, ServiceBusTriggerAttribute> Triggers()
    {
        var assembly = typeof(ServiceBusGuardianFunction).Assembly;
        var result = new Dictionary<string, ServiceBusTriggerAttribute>(StringComparer.Ordinal);
        foreach (var type in assembly.GetTypes().Where(type => type.IsPublic && type.IsClass))
        {
            foreach (var method in type.GetMethods(BindingFlags.Public | BindingFlags.Instance | BindingFlags.Static))
            {
                var function = method.GetCustomAttribute<FunctionAttribute>();
                var trigger = method.GetParameters()
                    .Select(parameter => parameter.GetCustomAttribute<ServiceBusTriggerAttribute>())
                    .FirstOrDefault(attribute => attribute is not null);
                if (function is not null && trigger is not null)
                    result[function.Name] = trigger;
            }
        }

        return result;
    }

    [Fact]
    public void EveryConsumedQueueAndSubscriptionHasARegisteredTrigger()
    {
        var triggers = Triggers();

        Assert.Equal("transcription", triggers["sb_transcription"].QueueName);
        AssertTrigger(triggers, "sb_memory_writer", "memory.recorded", "memory-writer");
        AssertTrigger(triggers, "sb_memory_digest", "memory.recorded", "memory-digest");
        AssertTrigger(triggers, "sb_guardian", "memory.recorded", "guardian-review");
        AssertTrigger(triggers, "sb_owner_review", "memory.flagged", "owner-review");
        AssertTrigger(triggers, "sb_alias_requested", "alias.requested", "guardian-review");
        AssertTrigger(triggers, "sb_alias_updated", "alias.updated", "guardian-review");
    }

    private static void AssertTrigger(
        Dictionary<string, ServiceBusTriggerAttribute> triggers,
        string functionName,
        string topic,
        string subscription)
    {
        Assert.True(triggers.TryGetValue(functionName, out var trigger), $"Missing trigger {functionName}");
        Assert.Equal(topic, trigger!.TopicName);
        Assert.Equal(subscription, trigger.SubscriptionName);
        Assert.Equal("ServiceBusConnection", trigger.Connection);
    }
}
