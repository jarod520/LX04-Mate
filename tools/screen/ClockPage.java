package mate.screen;

import android.app.ActivityManager;
import android.app.KeyguardManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.os.PowerManager;
import java.io.IOException;
import java.util.List;
import java.util.concurrent.TimeUnit;

/** Only move from the already unlocked, interactive Xiaomi clock to Xiaomi Home. */
final class ClockPage {
    private static final String PKG="com.xiaomi.micolauncher";
    private static final ComponentName CLOCK=new ComponentName(PKG, PKG+".module.lockscreen.LockScreenActivity");
    private static final ComponentName HOME=new ComponentName(PKG, PKG+".Launcher");

    static String leave(Context system) {
        try {
            if (system.getSystemService(KeyguardManager.class).isKeyguardLocked()) return "locked";
            if (!system.getSystemService(PowerManager.class).isInteractive()) return "asleep";
            Intent home = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_RESET_TASK_IF_NEEDED);
            if (!HOME.equals(home.resolveActivity(system.getPackageManager()))) return "other-home";
            ActivityManager am = system.getSystemService(ActivityManager.class);
            if (am.getLockTaskModeState()!=ActivityManager.LOCK_TASK_MODE_NONE) return "pinned";
            List<ActivityManager.RunningTaskInfo> tasks = am.getRunningTasks(1);
            if (tasks.isEmpty()) return "other-page";
            if (HOME.equals(tasks.get(0).topActivity)) return "still-home";
            if (!CLOCK.equals(tasks.get(0).topActivity)) return "other-page";
            // An app_process has no Activity token. Ask ActivityManager to bring
            // the existing OEM Home task forward. No key events or global BACK.
            Process request = new ProcessBuilder("/system/bin/cmd", "activity", "start-activity",
                    "-a", Intent.ACTION_MAIN, "-c", Intent.CATEGORY_HOME, "-n",
                    HOME.flattenToShortString(), "-f", "0x10200000").redirectErrorStream(true).start();
            try {
                if (!request.waitFor(450,TimeUnit.MILLISECONDS)) return "timeout";
                return request.exitValue()==0 ? "home" : "unavailable";
            } finally { request.destroy(); }
        } catch (InterruptedException ignored) {
            Thread.currentThread().interrupt();
            return "interrupted";
        } catch (RuntimeException | IOException ignored) { return "unavailable"; }
    }
}
