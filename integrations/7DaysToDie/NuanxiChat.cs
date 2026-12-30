using System;
using System.Threading;
using HarmonyLib;

namespace Nuanxi.SevenDays
{
    public sealed class NuanxiMod : IModApi
    {
        public void InitMod(Mod mod)
        {
            if (GameManager.IsDedicatedServer) return;
            var harmony = new Harmony("nuanxi.sevendays.chat.v1");
            var submit = AccessTools.DeclaredMethod(typeof(XUiC_Chat), "TextInput_OnSubmitHandler",
                new Type[] { typeof(XUiController), typeof(string) });
            if (submit == null) { Log.Warning("[Nuanxi] Unsupported chat UI. Commands inactive."); return; }
            var before = new HarmonyMethod(typeof(LocalChat), "Submit");
            before.priority = Priority.First;
            harmony.Patch(submit, prefix: before);
            var open = AccessTools.DeclaredMethod(typeof(XUiC_Chat), "OnOpen");
            if (open != null) harmony.Patch(open, postfix: new HarmonyMethod(typeof(LocalChat), "Opened"));
            Log.Out("[Nuanxi] Local chat v1.0 enabled. Use /nx ping.");
        }
    }

    internal static class LocalChat
    {
        private static int busy;
        private static WeakReference lastUI;
        private const string Guide = "本机对话已启用。输入 /nx 问题 或 /暖汐 问题，/nx ping 检查连接，/nx clear 清空游戏对话上下文。";

        public static void Opened(XUiC_Chat __instance)
        {
            try
            {
                XUi ui = __instance.xui;
                if (lastUI != null && Object.ReferenceEquals(lastUI.Target, ui)) return;
                if (Print(ui, Guide)) lastUI = new WeakReference(ui);
            }
            catch (Exception) { Log.Warning("[Nuanxi] Chat UI not ready."); }
        }

        // Harmony argument index 1 is the input text. Only handled commands skip the original sender.
        public static bool Submit(XUiC_Chat __instance, ref string __1)
        {
            string text;
            if (!ChatWire.Parse(__1, out text)) return true;
            __1 = String.Empty;
            try
            {
                var ui = __instance.xui;
                __instance.txtInput.Text = "";
                __instance.TextInput_OnInputAbortedHandler(__instance.txtInput);
                if (text.Length == 0 || text == "帮助" || String.Equals(text, "help", StringComparison.OrdinalIgnoreCase))
                    Print(ui, Guide);
                else if (text.Length > ChatWire.MaxChars)
                    Print(ui, "问题太长，请分成几句再发。");
                else if (Interlocked.CompareExchange(ref busy, 1, 0) != 0)
                    Print(ui, "还在等待上一条回答，请稍候。");
                else
                {
                    try
                    {
                        if (!Print(ui, "正在联系暖汐…")) { Interlocked.Exchange(ref busy, 0); return false; }
                        if (!ThreadPool.QueueUserWorkItem(delegate(object unused) { Request(ui, text); }))
                            throw new InvalidOperationException();
                    }
                    catch (Exception) { Interlocked.Exchange(ref busy, 0); Print(ui, "暂时无法发送，请重试。"); }
                }
            }
            catch (Exception) { Log.Warning("[Nuanxi] Could not handle local chat. No message sent to the game."); }
            return false;
        }

        private static void Request(XUi ui, string text)
        {
            try
            {
                string reply = ChatWire.Ask(text);
                ThreadManager.AddSingleTaskMainThread("NuanxiLocalChat", delegate(object unused)
                {
                    try
                    {
                        LocalPlayerUI player = LocalPlayerUI.GetUIForPrimaryPlayer();
                        if (player != null && Object.ReferenceEquals(player.xui, ui)) Print(ui, reply);
                    }
                    catch (Exception) { Log.Warning("[Nuanxi] Chat UI closed."); }
                }, null);
            }
            catch (Exception) { Log.Warning("[Nuanxi] Cannot schedule local chat output."); }
            finally { Interlocked.Exchange(ref busy, 0); }
        }

        // PlainTextLocal only renders on this client's XUi. Never call a server chat or console API.
        private static bool Print(XUi ui, string text)
        {
            var group = ui.FindWindowGroupByName(XUiC_ChatOutput.ID);
            if (group == null) return false;
            var output = group.GetChildByType<XUiC_ChatOutput>();
            if (output == null || output.txtOutput == null) return false;
            output.addMessage(EnumGameMessages.PlainTextLocal, EChatType.Global, EChatDirection.None,
                "[FFB176]暖汐[-]  " + ChatWire.Plain(text), "", "");
            return true;
        }
    }
}
