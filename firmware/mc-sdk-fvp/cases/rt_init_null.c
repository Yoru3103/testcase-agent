#include <stddef.h>
#include <stdio.h>

#include "mc_runtime.h"
#include "mc_sse320_fvp.h"

int main(void)
{
    if (mc_rt_board_init() != MC_RT_OK) {
        return 2;
    }

    mc_rt_context *ctx = NULL;
    const mc_rt_status expected = MC_RT_INVALID_ARGUMENT;
    const mc_rt_status actual = mc_rt_init(NULL, &ctx);
    const int passed = actual == expected && ctx == NULL;

    printf("TC_RT_INIT_NULL %s expected=%ld actual=%ld ctx_null=%d\n",
           passed ? "PASS" : "FAIL",
           (long)expected, (long)actual, ctx == NULL);

    putchar(4);  /* 让 FVP 在收到 UART EOT 后退出。 */
    fflush(stdout);
    return passed ? 0 : 1;
}