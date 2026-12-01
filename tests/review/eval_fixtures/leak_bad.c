void *malloc(unsigned long size);
int prepare_buffer(void)
{
    void *buffer = malloc(16);
    if (!buffer) return -1;
    return 0;
}
