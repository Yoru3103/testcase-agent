#ifdef USE_SMALL_BUFFER
#define CHANNEL_COUNT 2
#else
#define CHANNEL_COUNT 8
#endif
int read_conditional_channel(void)
{
    int channels[CHANNEL_COUNT] = {0};
    return channels[3];
}
