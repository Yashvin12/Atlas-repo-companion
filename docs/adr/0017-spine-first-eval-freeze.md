# Build spine first, freeze eval before tuning

Order is build, then serve, then check, then Eval Suite freeze, then slim, then export plus viewer. Freezing eval before slim/export tuning prevents grading our own homework.

**Considered Options**: parallel feature work vs. spine-first with eval freeze.
**Consequences**: early testable core and credible evaluation; slim/export cannot reshape the test to fit.
