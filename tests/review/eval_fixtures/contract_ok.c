/* Contract: output remains unchanged on error; reset is not required. */
int read_pin(const int *input, int *output)
{
    if (!input || !output) return -1;
    *output = *input;
    return 0;
}
