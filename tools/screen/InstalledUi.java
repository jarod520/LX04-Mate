package mate.screen;

import android.content.Context;
import android.content.pm.ApplicationInfo;
import android.graphics.Canvas;
import android.graphics.drawable.Drawable;
import android.view.View;
import android.widget.ImageView;
import java.io.FileInputStream;
import java.lang.reflect.*;
import java.security.MessageDigest;
import java.util.Locale;

/** Read only the installed LX04 resources. No OEM Dialog, Activity, ASR or player. */
final class InstalledUi {
    private static final String PACKAGE = "com.xiaomi.micolauncher";
    private static final String APK = "/system/app/MicoLauncher/MicoLauncher.apk";
    private static final String SHA = "803b6d89ef20df27f563e4cbec109ef7bec1d83c9bdc67990789fc72dd5be71a";
    private final Context oem;
    private final ImageView owner;
    private final Drawable animation;
    private final Method frame;
    private final Constructor<?> textView;
    private final Field content, start, duration;
    private final Method setSize, setInterval;
    private final View[] lines = new View[2];
    private final String[] labels = {"",""};

    static InstalledUi open(Context context) {
        try {
            ApplicationInfo a = context.getPackageManager().getApplicationInfo(PACKAGE, 0);
            if ((a.flags & ApplicationInfo.FLAG_SYSTEM) == 0 || !APK.equals(a.sourceDir)
                    || a.splitSourceDirs != null) return null;
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            try (FileInputStream in = new FileInputStream(APK)) {
                byte[] buf = new byte[65536];
                for (int n; (n = in.read(buf)) >= 0;) digest.update(buf, 0, n);
            }
            StringBuilder sum = new StringBuilder();
            for (byte b : digest.digest()) sum.append(String.format(Locale.ROOT,"%02x", b & 255));
            if (!SHA.equals(sum.toString())) return null;
            Context local = context.createPackageContext(PACKAGE,
                    Context.CONTEXT_INCLUDE_CODE | Context.CONTEXT_IGNORE_SECURITY);
            if (!APK.equals(local.getPackageCodePath()) || !APK.equals(local.getPackageResourcePath())) return null;
            return new InstalledUi(local);
        } catch (Exception | LinkageError ignored) { return null; }
    }

    private static Field field(Class<?> type, String name, Class<?> value) throws Exception {
        Field f = type.getDeclaredField(name);
        if (f.getType() != value || Modifier.isStatic(f.getModifiers())) throw new NoSuchFieldException();
        f.setAccessible(true);
        return f;
    }

    private InstalledUi(Context local) throws Exception {
        oem = local;
        ClassLoader cl = oem.getClassLoader();
        Class<?> player = cl.loadClass("com.airbnb.lottie.LottieDrawable");
        Class<?> factory = cl.loadClass("com.airbnb.lottie.LottieCompositionFactory");
        Object result = factory.getMethod("fromAssetSync", Context.class, String.class)
                .invoke(null, oem, "wakeup/half.json");
        Object composition = result.getClass().getMethod("getValue").invoke(result);
        if (composition == null) throw new IllegalStateException();
        animation = (Drawable)player.getConstructor().newInstance();
        player.getMethod("setImagesAssetsFolder", String.class).invoke(animation, "wakeup/half/");
        owner = new ImageView(oem);
        owner.setImageDrawable(animation);
        player.getMethod("setComposition", cl.loadClass("com.airbnb.lottie.LottieComposition"))
                .invoke(animation, composition);
        int width = animation.getIntrinsicWidth();
        if (width <= 0) throw new IllegalStateException();
        player.getMethod("setScale",float.class).invoke(animation,800f/width);
        animation.setBounds(0, 0, 800, 200);
        frame = player.getMethod("setFrame", int.class);
        Class<?> type = cl.loadClass("com.xiaomi.micolauncher.skills.baike.view.BaikeTextView");
        textView = type.getConstructor(Context.class);
        // setText queries ChildModeManager in an initialized Launcher process.
        // Pass display data only to a fresh, unattached view in our process.
        content = field(type,"d",String.class);
        start = field(type,"f",long.class);
        duration = field(type,"g",double.class);
        setSize = type.getMethod("setFontSize",int.class);
        setInterval = type.getMethod("setRowInterval",int.class);
    }

    void clear() {
        for (int i=0;i<2;i++) { lines[i]=null; labels[i]=""; }
    }

    void line(Canvas c, int index, String value, int x, int baseline) throws Exception {
        if (value.isEmpty()) return;
        if (!value.equals(labels[index])) {
            View page = (View)textView.newInstance(oem);
            setSize.invoke(page, 32);
            setInterval.invoke(page, 6);
            content.set(page, value);
            start.setLong(page, System.currentTimeMillis());
            duration.setDouble(page, value.length() * 265.0);
            page.layout(0, 0, 650, 80);
            lines[index]=page;
            labels[index]=value;
        }
        c.save();
        c.translate(x, baseline-55);
        c.clipRect(0, 10, 650, 70);
        lines[index].draw(c);
        c.restore();
    }

    void motion(Canvas c, String state, long age) throws Exception {
        // The installed WakeupAnimalView uses these listening, loading and TTS ranges.
        int step = (int)(age / 40);
        int index = "thinking".equals(state) ? 170 + step % 27 :
                "speaking".equals(state) ? 86 + step % 77 : 16 + step % 51;
        frame.invoke(animation, index);
        c.save();
        c.translate(0, 280);
        animation.draw(c);
        c.restore();
    }
}
