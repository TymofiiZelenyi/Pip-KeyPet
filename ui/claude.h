/* Claude Code on the keychain: what the Claude desktop app tells us (Hardware Buddy: sessions, the last answer) and
   the permission requests (from Hardware Buddy when it sends one, or from the little bridge on the Mac), answered with
   the side buttons. Portable LVGL code: the firmware feeds it from BLE, pipsim from its events.
   Nothing is shown and nothing is answered unless Claude mode is on (the "Claude" app turns it on). */
#pragma once
#include "lvgl.h"
#include <stdbool.h>

enum { CLAUDE_SRC_BUDDY, CLAUDE_SRC_BRIDGE }; /* who asked: the answer goes back the same way */

/* ---------- host -> UI ---------- */
void claude_link(bool on);                                       /* Hardware Buddy is talking to us (or went quiet) */
void claude_snapshot(int total, int running, int waiting, const char *msg); /* a heartbeat: counts and the one-line summary */
void claude_text(const char *text);                              /* the newest answer's text (any length, trimmed here) */
void claude_ask(int src, const char *id, const char *proj, const char *tool, const char *summary); /* a permission request */
void claude_cancel(int src, const char *id);                     /* answered elsewhere or expired: take it off the screen */

/* ---------- UI -> host ---------- */
void claude_on_answer(void (*cb)(int src, const char *id, bool allow)); /* a button press: only ever on a press */
void claude_on_seen(void (*cb)(int src, const char *id));               /* the request is on screen */
void claude_on_mode(void (*cb)(bool on));                               /* Claude mode switched */

/* ---------- mode ---------- */
void claude_mode(bool on); /* off after every boot; the Claude app turns it on, its top button switches it */
bool claude_mode_on(void);
bool claude_linked(void);

/* ---------- for the shell, the app list and the sim ---------- */
bool claude_button(int id);    /* the request overlay and the banner take the side buttons first */
const char *claude_where(void); /* "ask", "cbanner" or NULL */
void claude_app_open(lv_obj_t *scr);
void claude_app_close(void);
bool claude_app_button(int id);
int claude_asks(void);          /* requests waiting (shown + queued) */
const char *claude_last_answer(void); /* "allow", "deny" or "-" */
