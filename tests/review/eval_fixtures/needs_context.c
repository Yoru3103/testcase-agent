/* Whether this loop is allowed depends on its task/ISR context and watchdog contract. */
void wait_ready(volatile unsigned int *status)
{
    while ((*status & 1u) == 0u) {
    }
}
