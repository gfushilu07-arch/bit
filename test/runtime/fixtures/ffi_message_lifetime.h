/* A C API with a borrowed message valid until the next operation or close.
   The backing array stays allocated. Reject an expired generation before
   exposing any address, and count the wrapper's acquired/released resource. */
static char fixture_message[8] = "first";
static uint64_t fixture_epoch;
static int fixture_active, fixture_acquired, fixture_released, fixture_refused;

uint64_t lifetime_open(void) {
    if (fixture_active) return 0;
    fixture_active = 1;
    ++fixture_acquired;
    return ++fixture_epoch;
}
uint64_t lifetime_address(uint64_t epoch) {
    if (!fixture_active || epoch != fixture_epoch) {
        ++fixture_refused;
        return 0;
    }
    return (uint64_t)(uintptr_t)fixture_message;
}
uint64_t lifetime_advance(void) {
    if (!fixture_active) return 0;
    memcpy(fixture_message, "second", 7);
    return ++fixture_epoch;
}
void lifetime_close(void) {
    if (fixture_active) { ++fixture_released; fixture_active = 0; }
}
int64_t lifetime_acquired(void) { return fixture_acquired; }
int64_t lifetime_released(void) { return fixture_released; }
int64_t lifetime_refused(void) { return fixture_refused; }
