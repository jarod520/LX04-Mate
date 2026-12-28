package mate.screen;

import android.content.Context;
import android.graphics.*;
import android.net.LocalSocket;
import android.net.LocalSocketAddress;
import android.os.*;
import android.text.*;
import android.view.*;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;

/** Android 8 LX04 optional local-only console. No microphone, storage or focus. */
public final class MateScreen {
    static final DisplayPolicy model = new DisplayPolicy();
    static long now() { return SystemClock.elapsedRealtime(); }

    static void listen() {
        try (LocalSocket socket = new LocalSocket(LocalSocket.SOCKET_DGRAM)) {
            socket.bind(new LocalSocketAddress("/dev/lx04-mate-screen/ui.sock",
                        LocalSocketAddress.Namespace.FILESYSTEM));
            InputStream in = socket.getInputStream();
            byte[] buffer = new byte[66560];
            while (true) {
                int size = in.read(buffer);
                if (size < 0) break;
                try {
                    if (size == buffer.length) throw new IOException();
                    JSONObject event = new JSONObject(new String(buffer,0,size,StandardCharsets.UTF_8));
                    model.update(event.getString("state"),event.optString("text",""),now());
                } catch (Exception ignored) { model.update("idle","",now()); }
            }
        } catch (IOException e) {
            System.err.println("local display socket unavailable");
        }
        System.exit(3);
    }

    static void watch(Context context) {
        while (true) {
            if (model.pending(now())) {
                HttpURLConnection c = null;
                try {
                    c = (HttpURLConnection)new URL("http://127.0.0.1:7979/state").openConnection(Proxy.NO_PROXY);
                    c.setInstanceFollowRedirects(false);
                    c.setUseCaches(false);
                    c.setConnectTimeout(250);
                    c.setReadTimeout(300);
                    if (c.getResponseCode()!=200) throw new IOException();
                    ByteArrayOutputStream out = new ByteArrayOutputStream();
                    try (InputStream body = c.getInputStream()) {
                        byte[] buf = new byte[2048];
                        for (int n; (n=body.read(buf))>=0;) {
                            if (n + out.size() > 131072) throw new IOException();
                            out.write(buf,0,n);
                        }
                    }
                    JSONArray popups = new JSONObject(out.toString("UTF-8")).getJSONArray("popups");
                    // Yield to any popup, including doorbell-shared-live.
                    model.observe(true,popups.length()>0,now());
                    if (model.takeClock(now())) {
                        String result=ClockPage.leave(context);
                        model.clockResult(result,now());
                    }
                } catch (Exception ignored) { model.observe(false,false,now()); }
                finally { if (c!=null) c.disconnect(); }
            }
            SystemClock.sleep(model.pending(now())?240:140);
        }
    }

    static final class Card extends View {
        final Captions captionsView = new Captions();
        String lastStage = "";
        int animated, captions;
        InstalledUi nativeUi;
        Card(Context c) { super(c); }
        // A single in-memory filesystem snapshot, never text, audio, or request IDs.
        void status(String stage) {
            if (stage.equals(lastStage)) return;
            lastStage=stage;
            if (stage.endsWith("caption")) captions++;
            if ("listening".equals(stage) || "thinking".equals(stage)) animated++;
            String summary=(nativeUi==null?"fallback":"installed")+" "+stage+
                    " animated="+animated+" captions="+captions+"\n";
            File next=new File("/dev/lx04-mate-screen/health.next");
            try {
                try (FileOutputStream f=new FileOutputStream(next)) {
                    f.write(summary.getBytes(StandardCharsets.US_ASCII));
                }
                next.renameTo(new File("/dev/lx04-mate-screen/health"));
            } catch (IOException ignored) { }
        }
        @Override protected void onDraw(Canvas canvas) {
            long t = now();
            String state, text, question, role;
            long age;
            synchronized (model) {
                state=model.shown(t);
                if ("idle".equals(state)) return;
                text=model.answer(t);
                question=model.question(t);
                role=model.role(t);
                age=model.age(t);
            }
            int checkpoint = canvas.save();
            try {
                captionsView.draw(canvas,nativeUi,state,role,question,text,age);
            } catch (Exception | LinkageError failure) {
                if (nativeUi != null) nativeUi.clear();
                nativeUi = null;
            } finally { canvas.restoreToCount(checkpoint); }
            String flag = text.isEmpty()?state:("speaking".equals(role)?"caption":role);
            if (!question.isEmpty()) flag="q-"+flag;
            status(flag);
            postInvalidateDelayed(50);
        }
        void erase() {
            captionsView.clear();
            if (nativeUi!=null) nativeUi.clear();
            status("idle");
        }
    }

    public static void main(String[] args) throws Exception {
        Looper.prepareMainLooper();
        Class<?> thread=Class.forName("android.app.ActivityThread");
        Object at=thread.getMethod("systemMain").invoke(null);
        Context context=(Context)thread.getMethod("getSystemContext").invoke(at);
        WindowManager wm=(WindowManager)context.getSystemService(Context.WINDOW_SERVICE);
        Card view=new Card(context);
        view.nativeUi = InstalledUi.open(context);
        view.status("idle");
        WindowManager.LayoutParams p=new WindowManager.LayoutParams(800,480,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE|WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE|
            WindowManager.LayoutParams.FLAG_SECURE,
            PixelFormat.TRANSLUCENT);
        p.setTitle("LX04 Mate");
        p.gravity=Gravity.BOTTOM|Gravity.CENTER_HORIZONTAL;
        p.y=0;
        Handler main=new Handler(Looper.getMainLooper());
        main.post(new Runnable(){
            boolean attached;
            @Override public void run(){
                boolean visible=!model.shown(now()).equals("idle");
                if(visible && !attached) {
                    wm.addView(view,p);
                    attached=true;
                } else if(!visible && attached) {
                    wm.removeViewImmediate(view);
                    view.erase();
                    attached=false;
                }
                main.postDelayed(this,attached?90:160);
            }
        });
        new Thread(()->watch(context),"mate-display-guard").start();
        new Thread(MateScreen::listen,"mate-display-input").start();
        Looper.loop();
    }
}
