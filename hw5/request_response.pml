/* P08/P09 request-response Kripke structure. */
#define IDLE 0
#define REQ  1
#define ACK  2
#define ERR  3

byte state = IDLE;
bool pending = false;

#define idle  (state == IDLE)
#define req   (state == REQ)
#define ack   (state == ACK)
#define error (state == ERR)

active proctype Protocol() {
    do
    :: idle ->
        atomic {
            state = REQ;
            pending = true
        }
    :: req ->
        if
#ifdef RETRY_LOOP
        :: state = REQ /* P09 edge s1 -> s1: request may wait forever. */
#endif
        :: state = ACK
        fi
    :: ack ->
        atomic {
            state = IDLE;
            pending = false
        }
    :: error ->
        state = ERR
    od
}

/* Safety: only an outstanding request can be acknowledged. */
ltl ack_has_request { [] (ack -> pending) }

/* Safety: the idle state has no outstanding request. */
ltl idle_is_clear { [] (idle -> !pending) }

/* Safety: error is unreachable from the specified initial state. */
ltl no_error { [] (!error) }

/* Liveness: every request is eventually acknowledged. */
ltl request_gets_ack { [] (req -> <> ack) }

/* Liveness: at least one acknowledgment eventually occurs. */
ltl eventual_ack { <> ack }
