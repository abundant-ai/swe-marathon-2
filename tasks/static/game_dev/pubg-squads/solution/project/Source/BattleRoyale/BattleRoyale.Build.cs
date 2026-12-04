using UnrealBuildTool;

/** Dependencies used by the rendered game, networking and its player-facing UI. */
public class BattleRoyale : ModuleRules
{
    /** Register only the runtime modules used by the editor and the packaged client. */
    public BattleRoyale(ReadOnlyTargetRules target) : base(target)
    {
        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
        PublicDependencyModuleNames.AddRange(new[] { "Core", "CoreUObject", "Engine", "InputCore", "SlateCore", "Slate", "UMG", "ProceduralMeshComponent" });
    }
}
