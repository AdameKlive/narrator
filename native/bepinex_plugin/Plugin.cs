using System;
using System.Runtime.CompilerServices;
using BepInEx;
using HarmonyLib;

namespace Narrator.Subtitles
{
    [BepInPlugin(PluginId, "Narrator Subtitles", "0.1.0")]
    public sealed class Plugin : BaseUnityPlugin
    {
        internal const string PluginId = "pl.narrator.subtitles";
        internal static PipeSender? Sender;
        private Harmony? harmony;

        private void Awake()
        {
            // Empty configuration emits nothing. Safety decisions belong to Runtime.
            var gameId = Config.Bind("Pipe", "GameId", "", "Identyfikator zgodny z presetem Runtime").Value;
            if (string.IsNullOrEmpty(gameId)) return;
            try
            {
                Sender = new PipeSender(gameId);
                harmony = new Harmony(PluginId);
                harmony.PatchAll(typeof(Plugin).Assembly);
                if (Config.Bind("Example", "EmitExample", false, "Wywołaj fikcyjny komponent demonstracyjny").Value)
                    new ExampleSubtitleComponent().ShowSubtitle("subtitle/example/001", "Przykład", "Narrator");
            }
            catch (Exception error)
            {
                Logger.LogError(error);
                OnDestroy();
            }
        }

        private void OnDestroy()
        {
            harmony?.UnpatchSelf();
            harmony = null;
            var sender = Sender;
            Sender = null;
            sender?.Dispose();
        }
    }

    // Fictional target. Replace the type/method after inspecting a specific game's ABI.
    // No source text/speaker fields are sent: current Runtime consumes only event_id.
    public sealed class ExampleSubtitleComponent
    {
        public string LastText { get; private set; } = "";
        [MethodImpl(MethodImplOptions.NoInlining)]
        public void ShowSubtitle(string eventId, string text, string speaker) { LastText = text; }
    }

    [HarmonyPatch(typeof(ExampleSubtitleComponent), nameof(ExampleSubtitleComponent.ShowSubtitle),
        new Type[] { typeof(string), typeof(string), typeof(string) })]
    internal static class SubtitlePatch
    {
        // Positional argument survives different parameter names in a future adapter.
        [HarmonyPostfix]
        private static void Postfix(string __0) { Plugin.Sender?.TrySend(__0); }
    }
}
