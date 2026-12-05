using UnrealBuildTool;
public class GameObserve : ModuleRules
{
	public GameObserve(ReadOnlyTargetRules Target) : base(Target)
	{
		PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
		PublicDependencyModuleNames.AddRange(new string[] { "Core", "CoreUObject", "Engine", "InputCore", "EnhancedInput" });
		PrivateDependencyModuleNames.AddRange(new string[] { "Json", "Slate", "SlateCore", "UMG", "AudioMixer", "RenderCore", "ApplicationCore", "NavigationSystem" });
	}
}
