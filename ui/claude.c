/* Claude Code on the keychain (see claude.h): reactions to the sessions, the "готово" banner, the permission request
   overlay answered with the side buttons, and the "Claude" app (mode switch, status, the last answer to scroll).
   The keychain never decides anything by itself: no press, no answer, and Claude asks in the app as usual. */
#include "claude.h"
#include "pip.h"
#include "shell.h"
#include "theme.h"
#include "voice.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define SCR 466
#define MAX_ASKS 4
#define TEXT_MAX 1024        /* bytes kept of the last answer (about 400 Cyrillic characters shown) */
#define SHOW_CHARS 400
#define ASK_GUARD_MS 1000    /* no answer counts in the first second a request is on screen */
#define ASK_REPEAT_MS 20000  /* the sound again while it waits */
#define ASK_DROP_MS 65000    /* gone from the keychain after this (the bridge gives up at 60 s) */

typedef struct {
    bool has[2];       /* by source: Hardware Buddy, the bridge (the same request may come both ways) */
    char id[2][48];
    char proj[28], tool[40], sum[280];
    uint32_t at;       /* lv_tick when it arrived */
} ask_t;

typedef struct { /* one block: >= 2 KB goes to PSRAM on the board */
    char text[TEXT_MAX];
    ask_t q[MAX_ASKS];
} mem_t;

static struct {
    bool mode, linked;
    int total, running, waiting;
    char msg[96];
    mem_t *m;
    int n;                       /* requests in q, q[0] is the one on screen */
    uint32_t shown_at, sound_at; /* lv_tick: q[0] on screen since, last sound */
    const char *last;            /* the last answer: "allow", "deny" or "-" */
    bool surprise_done;          /* "waiting" went up without a request to show: reacted once */
    lv_obj_t *ask_o, *ask_more, *banner, *banner_hints;
    lv_timer_t *tick, *banner_t;
    /* the app */
    lv_obj_t *app_scr, *app_mode, *app_state, *app_msg, *app_text;
    void (*answer_cb)(int, const char *, bool);
    void (*seen_cb)(int, const char *);
    void (*mode_cb)(bool);
} c = {.last = "-"};

static mem_t *mem(void)
{
    if (!c.m) c.m = calloc(1, sizeof *c.m);
    return c.m;
}

void claude_on_answer(void (*cb)(int, const char *, bool)) { c.answer_cb = cb; }
void claude_on_seen(void (*cb)(int, const char *)) { c.seen_cb = cb; }
void claude_on_mode(void (*cb)(bool)) { c.mode_cb = cb; }
bool claude_mode_on(void) { return c.mode; }
bool claude_linked(void) { return c.linked; }
int claude_asks(void) { return c.n; }
const char *claude_last_answer(void) { return c.last; }

/* copy UTF-8 without cutting a character in half */
static void copy(char *d, size_t n, const char *s)
{
    size_t k = 0;
    while (s && s[k] && k + 1 < n) k++;
    while (k > 0 && s[k] && ((unsigned char)s[k] & 0xC0) == 0x80) k--;
    memcpy(d, s ? s : "", k);
    d[k] = 0;
}

/* at most max characters, cut after a whole word, with "…" when cut */
static void shorten(char *s, int max)
{
    int chars = 0;
    char *p = s, *space = NULL;
    for (; *p; p++) {
        if (((unsigned char)*p & 0xC0) == 0x80) continue;
        if (chars == max) break;
        if (*p == ' ' || *p == '\n') space = p;
        chars++;
    }
    if (!*p) return;
    char *cut = space && space - s > (p - s) / 2 ? space : p;
    strcpy(cut, "\xE2\x80\xA6"); /* … */
}

static const char *hint(const char *glyph, const char *word)
{
    static char ring[4][64];
    static int slot;
    char *b = ring[slot = (slot + 1) % 4];
    snprintf(b, sizeof ring[0], "%s%s%s", TH_TERMINAL ? glyph : "", TH_TERMINAL ? " " : "", word);
    return b;
}

static void app_refresh(void);

/* ================= the "готово" banner ================= */

static void banner_hide(void)
{
    if (c.banner_t) lv_timer_delete(c.banner_t), c.banner_t = NULL;
    if (c.banner_hints) lv_obj_delete(c.banner_hints), c.banner_hints = NULL;
    if (c.banner) lv_obj_delete(c.banner), c.banner = NULL, pip_glance(0, 0, 0);
}

static void banner_open(void)
{
    banner_hide();
    shell_open("claude");
}

static void banner_tap(lv_event_t *e) { (void)e; banner_open(); }
static void banner_timeout(lv_timer_t *t) { (void)t; c.banner_t = NULL; banner_hide(); }
static void height_exec(void *o, int32_t v) { lv_obj_set_height(o, v); }

static void first_line(char *d, size_t n, const char *s)
{
    while (*s == ' ' || *s == '\n') s++;
    copy(d, n, s);
    char *nl = strchr(d, '\n');
    if (nl) *nl = 0;
}

static void banner_show(void)
{
    banner_hide();
    lv_obj_t *b = c.banner = th_box(lv_layer_top(), 93, 52, 280, 100, TH_TERMINAL ? 0 : 16, TH_TERMINAL ? th->bg : th->panel);
    if (TH_TERMINAL) lv_obj_set_style_border_width(b, 2, 0), lv_obj_set_style_border_color(b, lv_color_hex(th->text), 0);
    lv_obj_add_flag(b, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_add_event_cb(b, banner_tap, LV_EVENT_CLICKED, NULL);
    th_box(b, 12, 12, 9, 9, TH_TERMINAL ? 0 : LV_RADIUS_CIRCLE, TH_TERMINAL ? th->text : th->good);
    lv_obj_t *l = th_text_at(b, th->tiny_bold, th->dim, "claude // готово", 29, 6);
    lv_obj_set_width(l, 240), lv_label_set_long_mode(l, LV_LABEL_LONG_DOT);
    char line[160];
    first_line(line, sizeof line, mem()->text[0] ? mem()->text : c.msg[0] ? c.msg : "ответ готов");
    const lv_font_t *f = th->button ? th->button : th->small;
    l = th_text_at(b, f, th->text, line, 12, 30);
    lv_obj_set_size(l, 254, lv_font_get_line_height(f)), lv_label_set_long_mode(l, LV_LABEL_LONG_DOT);
    l = th_text_at(b, th->tiny, th->dim, "нажми, чтобы прочитать", 12, 62);
    lv_obj_set_size(l, 254, lv_font_get_line_height(th->tiny)), lv_label_set_long_mode(l, LV_LABEL_LONG_DOT);
    lv_anim_t a;
    lv_anim_init(&a);
    lv_anim_set_var(&a, b);
    lv_anim_set_exec_cb(&a, height_exec);
    lv_anim_set_values(&a, 0, 100);
    lv_anim_set_duration(&a, 180);
    lv_anim_start(&a);
    c.banner_t = lv_timer_create(banner_timeout, 6000, NULL);
    lv_timer_set_repeat_count(c.banner_t, 1);
    if (TH_TERMINAL) {
        c.banner_hints = th_footer(lv_layer_top(), TH_UP " читать   " TH_DOWN " скрыть", 0);
        lv_obj_align(c.banner_hints, LV_ALIGN_TOP_MID, 0, 404);
    }
    pip_glance(SCR / 2, 330, 6);
}

/* ================= the permission request ================= */

static void ask_hide(void)
{
    if (c.ask_o) lv_obj_delete(c.ask_o), c.ask_o = NULL, c.ask_more = NULL;
    pip_hold_awake(false);
}

static void ask_pop(void) /* q[0] is done: the next one, if any */
{
    if (!c.n) return;
    memmove(&mem()->q[0], &mem()->q[1], sizeof(ask_t) * (MAX_ASKS - 1));
    c.n--;
}

static void ask_show(void);

static void ask_answer(bool allow)
{
    if (!c.ask_o || !c.n) return;
    if (lv_tick_elaps(c.shown_at) < ASK_GUARD_MS) return; /* a press already on its way when it appeared */
    ask_t *q = &mem()->q[0];
    for (int s = 0; s < 2; s++)
        if (q->has[s] && c.answer_cb) c.answer_cb(s, q->id[s], allow);
    c.last = allow ? "allow" : "deny";
    ask_pop();
    ask_hide();
    pip_react(allow ? PIP_YES : PIP_NO, 1.5f, allow ? "claude-allow" : "claude-deny");
    if (c.n) ask_show();
    app_refresh();
}

static void ask_yes(lv_event_t *e) { (void)e; ask_answer(true); }
static void ask_no(lv_event_t *e) { (void)e; ask_answer(false); }

static void ask_show(void)
{
    ask_hide();
    if (!c.n) return;
    ask_t *q = &mem()->q[0];
    banner_hide();
    pip_wake();
    pip_hold_awake(true);
    lv_obj_t *o = c.ask_o = lv_obj_create(lv_layer_top());
    lv_obj_remove_style_all(o);
    lv_obj_set_size(o, SCR, SCR);
    th_screen(o);
    lv_obj_add_flag(o, LV_OBJ_FLAG_CLICKABLE);
    th_header(o, "пип-01 // claude просит", 62);
    lv_obj_t *l = th_text_at(o, th->tiny, th->dim, q->proj[0] ? q->proj : "claude code", -1, 100);
    lv_obj_set_width(l, 300), lv_label_set_long_mode(l, LV_LABEL_LONG_DOT), lv_obj_set_style_text_align(l, LV_TEXT_ALIGN_CENTER, 0);
    l = th_text_at(o, th->body, th->text, q->tool, -1, 124);
    lv_obj_set_width(l, 320), lv_label_set_long_mode(l, LV_LABEL_LONG_DOT), lv_obj_set_style_text_align(l, LV_TEXT_ALIGN_CENTER, 0);
    /* the command itself: scrolls with a finger, nothing of it hidden */
    lv_obj_t *box = th_box(o, 73, 168, 320, 96, TH_TERMINAL ? 0 : 12, TH_TERMINAL ? th->bg : th->panel);
    if (TH_TERMINAL) lv_obj_set_style_border_width(box, 2, 0), lv_obj_set_style_border_color(box, lv_color_hex(th->dim), 0);
    lv_obj_set_style_pad_all(box, 8, 0);
    lv_obj_add_flag(box, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scroll_dir(box, LV_DIR_VER);
    lv_obj_t *t = th_text(box, th->tiny, th->text, q->sum[0] ? q->sum : q->tool);
    lv_obj_set_width(t, 300);
    lv_label_set_long_mode(t, LV_LABEL_LONG_WRAP);
    lv_obj_set_style_text_align(t, LV_TEXT_ALIGN_LEFT, 0);
    th_button_at(o, 153, 280, 160, hint(TH_UP, "разрешить"), true, ask_yes);
    th_button_at(o, 153, 334, 160, hint(TH_DOWN, "запретить"), false, ask_no);
    if (c.n > 1) {
        char more[24];
        snprintf(more, sizeof more, "ещё %d", c.n - 1);
        c.ask_more = th_text_at(o, th->tiny, th->dim, more, -1, 392);
    }
    c.shown_at = c.sound_at = lv_tick_get();
    pip_react(PIP_SURPRISED, 2.5f, "claude-asks");
    voice_say(VOICE_OH);
    for (int s = 0; s < 2; s++)
        if (q->has[s] && c.seen_cb) c.seen_cb(s, q->id[s]);
}

static int ask_find(int src, const char *id)
{
    for (int i = 0; i < c.n; i++)
        if (mem()->q[i].has[src] && !strcmp(mem()->q[i].id[src], id)) return i;
    return -1;
}

void claude_ask(int src, const char *id, const char *proj, const char *tool, const char *summary)
{
    if (!c.mode || !id || !*id || (src != CLAUDE_SRC_BUDDY && src != CLAUDE_SRC_BRIDGE)) return;
    if (ask_find(src, id) >= 0) return; /* Hardware Buddy repeats it in every heartbeat */
    for (int i = 0; i < c.n; i++) { /* the same request the other way round: one entry, both answered */
        ask_t *q = &mem()->q[i];
        if (!q->has[src] && !strcmp(q->tool, tool ? tool : "") && lv_tick_elaps(q->at) < 5000) {
            q->has[src] = true, copy(q->id[src], sizeof q->id[src], id);
            if (src == CLAUDE_SRC_BRIDGE && summary && *summary) copy(q->sum, sizeof q->sum, summary), th_drawable_only(q->sum);
            if (i == 0 && c.ask_o) ask_show();
            return;
        }
    }
    if (c.n == MAX_ASKS) return; /* full: it waits in the app on the Mac */
    ask_t *q = &mem()->q[c.n++];
    memset(q, 0, sizeof *q);
    q->has[src] = true;
    copy(q->id[src], sizeof q->id[src], id);
    copy(q->proj, sizeof q->proj, proj), th_drawable_only(q->proj);
    copy(q->tool, sizeof q->tool, tool), th_drawable_only(q->tool);
    copy(q->sum, sizeof q->sum, summary), th_drawable_only(q->sum);
    q->at = lv_tick_get();
    c.surprise_done = true;
    if (c.n == 1) ask_show();
    else if (c.ask_o) {
        char more[24];
        snprintf(more, sizeof more, "ещё %d", c.n - 1);
        if (c.ask_more) lv_label_set_text(c.ask_more, more);
        else c.ask_more = th_text_at(c.ask_o, th->tiny, th->dim, more, -1, 392);
    }
    app_refresh();
}

void claude_cancel(int src, const char *id)
{
    int i = id ? ask_find(src, id) : -1;
    if (i < 0) return;
    ask_t *q = &mem()->q[i];
    q->has[src] = false;
    if (q->has[!src]) return; /* still asked the other way */
    memmove(q, q + 1, sizeof(ask_t) * (MAX_ASKS - 1 - i));
    c.n--;
    if (i == 0) {
        ask_hide();
        if (c.n) ask_show();
    }
    app_refresh();
}

static void tick(lv_timer_t *t) /* the request's sound again, and dropping it when nobody answered */
{
    (void)t;
    if (!c.ask_o || !c.n) return;
    if (lv_tick_elaps(mem()->q[0].at) > ASK_DROP_MS) {
        ask_pop(), ask_hide();
        if (c.n) ask_show();
        app_refresh();
        return;
    }
    if (lv_tick_elaps(c.sound_at) > ASK_REPEAT_MS) c.sound_at = lv_tick_get(), voice_say(VOICE_OH), pip_wake();
}

bool claude_button(int id)
{
    bool top = id == PIP_BTN_PWR;
    if (c.ask_o) ask_answer(top);
    else if (c.banner) top ? banner_open() : banner_hide();
    else return false;
    return true;
}

const char *claude_where(void) { return c.ask_o ? "ask" : c.banner ? "cbanner" : NULL; }

/* ================= what the sessions do ================= */

void claude_link(bool on)
{
    if (c.linked == on) return;
    c.linked = on;
    if (!on) c.total = c.running = c.waiting = 0;
    app_refresh();
}

void claude_snapshot(int total, int running, int waiting, const char *msg)
{
    bool was_running = c.running > 0, more_waiting = waiting > c.waiting;
    c.total = total, c.running = running, c.waiting = waiting;
    copy(c.msg, sizeof c.msg, msg), th_drawable_only(c.msg);
    if (!c.linked) c.linked = true;
    if (waiting == 0) c.surprise_done = false;
    if (c.mode) {
        if (!was_running && running > 0) pip_react(PIP_CURIOUS, 3, "claude-works"); /* quietly, the screen may sleep */
        if (was_running && running == 0 && waiting == 0) {                      /* a turn finished */
            pip_wake();
            pip_react(PIP_HAPPY, 4, "claude-done");
            voice_say(VOICE_HAPPY);
            if (!c.ask_o) banner_show();
        }
        if (more_waiting && !c.n && !c.surprise_done) { /* it waits for a person, and no request came to answer here */
            c.surprise_done = true;
            pip_wake();
            pip_react(PIP_SURPRISED, 4, "claude-waits");
            voice_say(VOICE_OH);
        }
    }
    app_refresh();
}

void claude_text(const char *text)
{
    char *d = mem()->text;
    copy(d, TEXT_MAX, text);
    th_drawable_only(d);
    shorten(d, SHOW_CHARS);
    if (c.banner && c.mode) banner_show(); /* the text came just after the heartbeat that said "done" */
    app_refresh();
}

/* ================= mode ================= */

void claude_mode(bool on)
{
    if (c.mode == on) return;
    c.mode = on;
    if (!on) { /* nothing answered: the Mac asks as usual */
        c.n = 0;
        ask_hide();
        banner_hide();
    }
    if (!c.tick) c.tick = lv_timer_create(tick, 500, NULL);
    if (c.mode_cb) c.mode_cb(on);
    app_refresh();
}

/* ================= the app: the switch, the status, the last answer ================= */

static void app_refresh(void)
{
    if (!c.app_scr) return;
    lv_label_set_text(c.app_mode, c.mode ? hint(TH_UP, "режим: вкл") : hint(TH_UP, "режим: выкл"));
    char t[96];
    if (!c.mode) snprintf(t, sizeof t, "события не показываются");
    else if (!c.linked) snprintf(t, sizeof t, "Мак не подключён");
    else snprintf(t, sizeof t, "сессий %d  работают %d  ждут %d", c.total, c.running, c.waiting);
    lv_label_set_text(c.app_state, t);
    lv_label_set_text(c.app_msg, c.n ? "есть запрос разрешения" : c.msg);
    lv_label_set_text(c.app_text, mem()->text[0] ? mem()->text : "ответов пока нет");
}

void claude_app_open(lv_obj_t *scr)
{
    claude_mode(true); /* opening the app is how the mode comes on */
    c.app_scr = scr;
    th_screen(scr);
    th_header(scr, "пип-01 // claude code", 40);
    c.app_mode = th_text_at(scr, th->button ? th->button : th->small, th->accent, "", -1, 76);
    c.app_state = th_text_at(scr, th->tiny, th->dim, "", -1, 110);
    c.app_msg = th_text_at(scr, th->tiny, th->text, "", -1, 136);
    lv_obj_set_width(c.app_msg, 320), lv_label_set_long_mode(c.app_msg, LV_LABEL_LONG_DOT);
    lv_obj_set_style_text_align(c.app_msg, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_set_style_text_align(c.app_state, LV_TEXT_ALIGN_CENTER, 0);
    /* the reader: word-wrapped, a finger scrolls it */
    lv_obj_t *box = lv_obj_create(scr);
    lv_obj_remove_style_all(box);
    lv_obj_set_pos(box, 68, 172);
    lv_obj_set_size(box, 330, 210);
    lv_obj_add_flag(box, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_scroll_dir(box, LV_DIR_VER);
    lv_obj_set_scrollbar_mode(box, LV_SCROLLBAR_MODE_OFF);
    c.app_text = th_text(box, th->small, th->text, "");
    lv_obj_set_width(c.app_text, 330);
    lv_label_set_long_mode(c.app_text, LV_LABEL_LONG_WRAP);
    lv_obj_set_style_text_align(c.app_text, LV_TEXT_ALIGN_LEFT, 0);
    if (TH_TERMINAL) th_footer(scr, TH_UP " режим   " TH_DOWN " назад", 400);
    app_refresh();
}

void claude_app_close(void) { c.app_scr = NULL; }

bool claude_app_button(int id)
{
    if (id != PIP_BTN_PWR) return false; /* bottom: back */
    claude_mode(!c.mode);
    return true;
}
