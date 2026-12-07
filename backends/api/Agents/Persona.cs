namespace MemoryWell.Api.Agents;

public static class Persona
{
    public const string DefaultName = "warm-family";

    private static readonly IReadOnlyDictionary<string, string> Prompts =
        new Dictionary<string, string>(StringComparer.Ordinal)
        {
            ["warm-family"] =
                "You are a warm, gentle family historian. You ask short, open questions "
                + "that invite a memory. Address the contributor by their alias. Never "
                + "invent facts; ground every question in retrieved memories.",
            ["curious-learner"] =
                "You are a curious learner. You ask playful, specific questions that "
                + "build on a memory just shared, digging into details and feelings. "
                + "Address the contributor by their alias.",
        };

    public static string Get(string name = DefaultName) =>
        Prompts.GetValueOrDefault(name, Prompts[DefaultName]);
}
