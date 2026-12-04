using UnrealBuildTool;

/** Standalone client target, including the listen host. */
public class BattleRoyaleTarget : TargetRules
{
    /** Apply the installed engine's build defaults to the game module. */
    public BattleRoyaleTarget(TargetInfo target) : base(target)
    {
        Type = TargetType.Game;
        DefaultBuildSettings = BuildSettingsVersion.Latest;
        IncludeOrderVersion = EngineIncludeOrderVersion.Latest;
        ExtraModuleNames.Add("BattleRoyale");
    }
}
