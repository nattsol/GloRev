// One Poll, one Waker, six wakes from another thread, each awaited for up to 1 s. Every wake must be delivered.
// mio 1.2.4 unpatched on macOS 10.12 and earlier: wakes 1, 3 and 5 are lost (patches/hardening/sandbox-03).
use mio::{Events, Poll, Token, Waker};
use std::{sync::Arc, thread, time::Duration};
fn main() {
    let mut poll = Poll::new().unwrap();
    let waker = Arc::new(Waker::new(poll.registry(), Token(7)).unwrap());
    let mut events = Events::with_capacity(8);
    let n = 6;
    let mut ok = 0;
    for i in 0..n {
        let w = waker.clone();
        let t = thread::spawn(move || {
            thread::sleep(Duration::from_millis(50));
            w.wake().unwrap();
        });
        poll.poll(&mut events, Some(Duration::from_millis(1000))).unwrap();
        let got = events.iter().any(|e| e.token() == Token(7));
        println!("wake {}: {}", i + 1, if got { "delivered" } else { "LOST" });
        if got { ok += 1; }
        t.join().unwrap();
    }
    println!("RESULT {} of {} wakes delivered", ok, n);
    std::process::exit(if ok == n { 0 } else { 1 });
}
