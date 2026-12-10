#include <nvml.h>
nvmlReturn_t nvmlInit_v2(void){return 0;}
nvmlReturn_t nvmlShutdown(void){return 0;}
nvmlReturn_t nvmlDeviceGetHandleByIndex_v2(unsigned i, nvmlDevice_t*d){return 0;}
nvmlReturn_t nvmlDeviceGetUtilizationRates(nvmlDevice_t d, nvmlUtilization_t*u){return 0;}
