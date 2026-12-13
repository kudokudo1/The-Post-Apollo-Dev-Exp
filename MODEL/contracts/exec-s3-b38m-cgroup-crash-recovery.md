# EXEC-S3 B38-M // Disposable cgroup v2 recovery after controller death

**PATIENT** // The-Post-Apollo-Dev-Exp  
**ROOM** // Hermes Integration Security / EXEC-S3  
**ROLE** // PXD external Hospital-compatible; no verified live registration  
**BASE** // B38-L #131 merged, #132 superseded; current main 6ac97da6e233f0fa1b976b1c6532a2be5faad1f6  
**STATE** // DRAFT · TEST ONLY · PRODUCTION HOLD

## IMPLEMENTATION

B38-L proved two distinct pidfd experiments. A live controller could retain
handles to known descendants through supervisor death; a separate S1
experiment pinned the wrapper and one observed sandbox child. Neither
could recover lost controller FDs, prove full cgroup membership or
reconstruct an interrupted stop.

B38-M tests a new kernel-backed recovery path in a disposable Ubuntu CI
runner, not the operator's Fedora host. A uniquely named transient systemd
service runs under the ordinary runner user with an explicit delegated
cgroup v2 subtree. The Python harness refuses root, unapproved environments,
or a service root outside the expected dedicated fixture unit. It creates
a fresh nonce-named *child* cgroup; never targets the service root.

A fixed cooperating entry helper moves itself into this new child group
before exec of the unchanged S1 Bubblewrap profile. A fixed synthetic
sandbox program forks, creates a separate session and forks a grandchild.
All remain inside the owned cgroup, with no cgroup mount exposed by S1.
The harness observes three readiness markers and a populated group.

The stop controller commits STOP_REQUESTED in disposable SQLite with the
group name and directory device/inode identity, then exits 77. The
coordinator remains alive to keep the fixture running and witness the
crash; it is not the recovering controller. A fresh controller opens the
same child directory using checked inode/device identity and dirfd-relative
core files, without retained pidfds or a descendant PID list. It writes
cgroup.kill and waits for the kernel's cgroup.events populated=0, then
commits STOP_OBSERVED. A separate case crashes after the kernel reports
empty but before the acknowledgment, and a fresh controller resumes
without replaying a completed state. The harness waits for its direct
wrapper process, verifies empty again and removes only the owned leaf.

The pids resource controller is not required or mistaken for cgroup.kill
feasibility (preserves merged B36-H7a semantics).

## HOW TO USE

Review the draft and GitHub Actions logs. Do not run the native fixture
on the operator's host. Offline parser/identity/transition tests can be
run without a cgroup write; native CI requires explicitly delegated service
and exact environment guards. No live provider or credential.

## VERIFY

Six offline negative/transition tests; two native S1 crash cases must
produce B38M_FAKE_CGROUP_RECOVERY_PASS with empty cgroup and durable stop
record, plus inherited B38-L kernel tests and B34/Grammar. No success
receipt if delegation, kernel core files, membership, crash sequencing,
empty state or identity checks fail.

## WATCH OUT FOR

**Not production containment.** Initial enrollment is cooperative,
not atomic with the authorization check. The controller has no durable
production B29 authority, and the test's standalone SQLite is not a live
ledger. Directory device/inode is same-boot fixture identity, not a
cryptographically authenticated capability or a reboot-persistent group
identity. The service and fixture coordinator survive the controller crash;
service-manager death, reboot, cgroup replacement by hostile same-UID
actors, uncooperative migration, other delegated writers and races with new
launches are not certified. The fixed S1 test is not arbitrary real model
execution. Kernel emptiness proves the *owned fixture cgroup* is empty at
observation, not all possibly escaped processes, remote stop or B33 result
authenticity. No credentials or real provider, no budget settlement, no
mandatory sender or atomic physical cancel/spawn. Production HOLD remains.

## CHECKLIST

- [x] B38-L integrated merge and supersession recovered from GitHub.
- [x] New isolated fake cgroup recovery harness and workflow.
- [ ] Actual delegated CI recovery and inherited regressions pass.
- [ ] Independent security review and operator merge acceptance.
- [ ] Real non-bypassable launch custody, authority and crash/reboot policy.
- [ ] Independent B33 response evidence and production gates.

## NEXT

Verify native CI and submit the bounded experiment for independent review.
Further implementation must bind trusted admission and cancellation to
protected cgroup lifecycle and independent response evidence.

## DECISIONS

B38-M is an opt-in disposable Linux CI experiment. B24 REAL_PROVIDER_DENY /
EXEC-S3 production HOLD unchanged; no workstation mutation, live
Hospital registration or merge authorization.
