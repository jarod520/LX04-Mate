package mate.screen;

import android.graphics.*;
import android.text.*;

/** Bottom captions at the LX04's physical 800 x 480 resolution. */
final class Captions {
    private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final TextPaint small = new TextPaint(Paint.ANTI_ALIAS_FLAG);
    private final TextPaint large = new TextPaint(Paint.ANTI_ALIAS_FLAG);
    private String question="", speech="";
    private StaticLayout user, answer;

    Captions() {
        paint.setTypeface(Typeface.DEFAULT);
        small.setTypeface(Typeface.DEFAULT);
        large.setTypeface(Typeface.DEFAULT);
        small.setTextSize(26);
        large.setTextSize(32);
        small.setColor(0xff465165);
        large.setColor(0xff0c1929);
    }
    void clear() { user=answer=null; question=speech=""; }

    private static StaticLayout lines(String s, TextPaint p) {
        if (s.isEmpty()) return null;
        return StaticLayout.Builder.obtain(s,0,s.length(),p,602)
                .setIncludePad(false).setBreakStrategy(Layout.BREAK_STRATEGY_SIMPLE)
                .setHyphenationFrequency(Layout.HYPHENATION_FREQUENCY_NONE).build();
    }

    private static String row(String s, StaticLayout layout, int n) {
        return s.substring(layout.getLineStart(n),layout.getLineEnd(n)).trim();
    }

    private void tag(Canvas c, String label, float top, boolean mine) {
        paint.setColor(mine?0xffe5ebf5:0xffd6f4f0);
        c.drawRoundRect(44,top,111,top+35,16,16,paint);
        paint.setColor(mine?0xff45526a:0xff006b63);
        paint.setTextSize(22);
        c.drawText(label,78-paint.measureText(label)/2,top+25,paint);
    }

    void draw(Canvas c, InstalledUi ui, String state, String role, String q,
              String spoken, long age) throws Exception {
        boolean waiting = "thinking".equals(state);
        boolean listening = "listening".equals(state) || "hearing".equals(state);
        String motion = "ack".equals(role) ? "listening" : state;
        if (ui!=null) ui.motion(c,motion,age);
        if (spoken.isEmpty() && q.isEmpty()) {
            clear();
            if (ui!=null) ui.clear();
            String hint = waiting ? "正在想" : listening ? "正在听" : "小智";
            paint.setColor(0xee101c30);
            c.drawRoundRect(302,303,498,366,32,32,paint);
            paint.setColor(waiting?0xffd6bcff:0xff66e3cd);
            for (int i=0;i<3;i++) {
                float dy=(float)(6+4*Math.sin(age*.009+i*1.6));
                float x=333+9*i;
                c.drawRoundRect(x,335-dy,x+5,335+dy,3,3,paint);
            }
            paint.setTextSize(29);
            paint.setColor(Color.WHITE);
            c.drawText(hint,371,345,paint);
            return;
        }
        String label = spoken.isEmpty() ? (waiting ? "正在想…" : "正在听…") : spoken;
        if (!q.equals(question)) {
            question=q;
            user=lines(q,small);
            if (ui!=null) ui.clear();
        }
        if (!label.equals(speech)) {
            speech=label;
            answer=lines(speech,large);
            if (ui!=null) ui.clear();
        }
        int qLines = user==null?0:Math.min(2,user.getLineCount());
        int aLines = Math.min(2,answer.getLineCount());
        int ai = (int)Math.min(answer.getLineCount()-aLines,age/4300);
        int qi = user==null?0:(int)Math.min(user.getLineCount()-qLines,age/4000);
        int bottom = 381;
        int top = bottom - 34 - 42*aLines - (qLines==0?0:34*qLines+22);
        paint.setColor(0x40000000);
        c.drawRoundRect(22,top+4,778,bottom+6,32,32,paint);
        paint.setColor(0xfafafcff);
        c.drawRoundRect(24,top,776,bottom,30,30,paint);
        int baseline=top+43;
        if (qLines>0) {
            tag(c,"你",baseline-26,true);
            for (int i=0;i<qLines;i++) c.drawText(row(question,user,qi+i),132,baseline+34*i,small);
            baseline+=34*qLines+22;
            paint.setColor(0xffdbe3ed);
            c.drawRect(46,baseline-36,754,baseline-35,paint);
        }
        tag(c,"小智",baseline-25,false);
        for (int i=0;i<aLines;i++) {
            String value=row(speech,answer,ai+i);
            if (ui!=null) ui.line(c,i,value,132,baseline+42*i);
            else c.drawText(value,132,baseline+42*i,large);
        }
    }
}
