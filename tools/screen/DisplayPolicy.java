package mate.screen;

/** A display lease can only be renewed by the current local Core. */
final class DisplayPolicy {
    private String state = "idle", text = "", question = "", role = "";
    private long expires, blockedUntil, pageStart, checkedUntil, holdUntil;
    private boolean checked, renewing;
    private long clockUntil, checkAgain;

    synchronized void update(String next, String answer, long now) {
        if (now >= expires) reset();
        if (now < blockedUntil) { reset(); return; }
        String value = answer == null ? "" : answer.trim();
        String source = next;
        if ("question".equals(next)) {
            question = value;
            next = "thinking";
        } else if ("filler".equals(next)) next = "thinking";
        else if ("ack".equals(next) || "prompt".equals(next)) next = "speaking";
        if (!("hearing".equals(next) || "listening".equals(next) ||
              "thinking".equals(next) || "speaking".equals(next))) {
            reset();
            return;
        }
        String safe = "speaking".equals(next) || "filler".equals(source) ? value : "";
        // device_confirmed and PlayFinished may be separate events. The first
        // one can contain an empty speaking state just before the window opens.
        if ("speaking".equals(next) && safe.isEmpty() && "speaking".equals(state)
                && !text.isEmpty()) { safe = text; source = role; }
        // Keep a short answer legible through the first part of the follow-up
        // window. Never retain it into incoming speech or a new question.
        if ("listening".equals(next) && "speaking".equals(role) && !text.isEmpty()) {
            if (!"listening".equals(state)) holdUntil = now + 1800;
            if (now < holdUntil) { safe = text; source = role; }
        } else holdUntil = 0;
        if ("hearing".equals(next) || "ack".equals(source)) question = "";
        if (!role.equals(source) || !safe.startsWith(text) || text.isEmpty()) pageStart = now;
        if ("idle".equals(state)) {
            checked = false;
            if ("listening".equals(next)) clockUntil = now + 1500;
        }
        state = next;
        role = source;
        text = safe;
        expires = now + ("thinking".equals(state) ? 18000 : "speaking".equals(state) ? 7100 : 11000);
    }

    synchronized void observe(boolean valid, boolean occupied, long now) {
        if (occupied) blockedUntil = now + 8000;
        if (!valid || occupied || now < blockedUntil) { reset(); return; }
        checkedUntil = now + 900;
        checked = true;
    }

    private void reset() {
        checked = renewing = false;
        state = "idle";
        text = question = role = "";
        expires = clockUntil = checkAgain = holdUntil = 0;
    }
    synchronized boolean takeClock(long now) {
        if ("idle".equals(shown(now))) return false;
        if (now >= clockUntil && (checkAgain==0 || now<checkAgain)) return false;
        renewing = checkAgain!=0;
        clockUntil = checkAgain = 0;
        return true;
    }
    synchronized void clockResult(String result, long now) {
        if ("idle".equals(shown(now))) return;
        // Only renew if we moved the clock ourselves. Lose ownership as soon
        // as the user switches apps. The firmware reopens the clock after 15s.
        if ("home".equals(result)) checkAgain = now + 14500;
        else if (renewing && "still-home".equals(result)) checkAgain = now + 900;
    }
    synchronized boolean pending(long now) {
        if (now >= expires) reset();
        return !"idle".equals(state);
    }
    synchronized String shown(long now) {
        if ("listening".equals(state) && now >= holdUntil) text = question = "";
        return pending(now) && checked && now < checkedUntil ? state : "idle";
    }
    synchronized String answer(long now) { return "idle".equals(shown(now)) ? "" : text; }
    synchronized String question(long now) { return "idle".equals(shown(now)) ? "" : question; }
    synchronized String role(long now) { return "idle".equals(shown(now)) ? "" : role; }
    synchronized long age(long now) { return Math.max(0, now - pageStart); }
}
