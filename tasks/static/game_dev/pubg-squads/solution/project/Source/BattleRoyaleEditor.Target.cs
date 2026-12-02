using UnrealBuildTool;

/** Editable project target, also used for cooking maps. */
public class BattleRoyaleEditorTarget : TargetRules
{
    /** Apply the installed engine's build defaults to the game module. */
    public BattleRoyaleEditorTarget(TargetInfo target) : base(target)
    {
        Type = TargetType.Editor;
        DefaultBuildSettings = BuildSettingsVersion.Latest;
        IncludeOrderVersion = EngineIncludeOrderVersion.Latest;
        ExtraModuleNames.Add("BattleRoyale");
    }
}
