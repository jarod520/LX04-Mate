package mate.screen;

import android.content.Context;
import android.graphics.*;
import android.os.Looper;
import java.io.FileOutputStream;

/** Device-only test process. No window, audio, network or display capture. */
public final class RenderCheck {
    public static void main(String[] args) throws Exception {
        Looper.prepareMainLooper();
        Class<?> thread = Class.forName("android.app.ActivityThread");
        Object at = thread.getMethod("systemMain").invoke(null);
        Context context = (Context)thread.getMethod("getSystemContext").invoke(at);
        Paint p = new Paint();
        p.setTypeface(Typeface.DEFAULT);
        InstalledUi ui = InstalledUi.open(context);
        if (ui == null) throw new AssertionError("firmware or viewer incompatible");
        Bitmap b = Bitmap.createBitmap(800,480,Bitmap.Config.ARGB_8888);
        Canvas c = new Canvas(b);
        Captions card=new Captions();
        for (String state : new String[]{"listening", "ack", "thinking", "speaking", "follow", "long"}) {
            int[] first = new int[800*480];
            int[] second = new int[first.length];
            for (int i = 0; i < 2; i++) {
                b.eraseColor(0xff14161a);
                String q = "一加一等于几？", a = "一加一等于二。", phase = "speaking", role = "speaking";
                if (state.equals("listening")) { q=a=""; phase=role="listening"; }
                if (state.equals("ack")) { q=""; a="我在"; role="ack"; }
                if (state.equals("thinking")) { phase="thinking"; role="filler"; a="我想想"; }
                if (state.equals("follow")) { q="再加三。"; a="二加三等于五。"; }
                if (state.equals("long")) {
                    q="可以给我讲一个小星星学会发光的故事吗？";
                    a="很久以前，在天空的一角，住着一颗小星星。它最喜欢看地上的小朋友们玩捉迷藏。";
                }
                card.draw(c,ui,phase,role,q,a,280+i*440);
                b.getPixels(i==0?first:second,0,800,0,0,800,480);
            }
            int changed=0, ink=0;
            for (int i=0; i<first.length; i++) {
                if (i>=386*800 && first[i]!=second[i]) changed++;
                if (i<155*800 && first[i]!=0xff14161a) throw new AssertionError("top obscured");
                if (i<380*800 && (first[i]&0xffffff)==0) ink++;
            }
            System.out.println(state+" motion="+changed+" ink="+ink);
            if (changed<500 || ("speaking".equals(state) && ink<50)) throw new AssertionError();
            if (args.length==1) {
                try (FileOutputStream out=new FileOutputStream(args[0]+"/"+state+".png")) {
                    b.compress(Bitmap.CompressFormat.PNG,100,out);
                }
            }
        }
        ui.clear();
        System.out.println("installed UI OK");
        System.exit(0);
    }
}
