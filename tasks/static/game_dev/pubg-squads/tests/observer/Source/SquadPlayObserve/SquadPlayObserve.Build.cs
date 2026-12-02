using UnrealBuildTool;

public class SquadPlayObserve : ModuleRules
{
    /** Build the observer against the engine's public runtime types and JSON writer. */
    public SquadPlayObserve(ReadOnlyTargetRules Target) : base(Target)
    {
        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
        PublicDependencyModuleNames.AddRange(new[] { "Core", "CoreUObject", "Engine", "InputCore", "Json" });
    }
}
