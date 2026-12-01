void *malloc(unsigned long size);
void free(void *ptr);
int prepare_buffer(void)
{
    void *buffer = malloc(16);
    if (!buffer) return -1;
    free(buffer);
    return 0;
}
