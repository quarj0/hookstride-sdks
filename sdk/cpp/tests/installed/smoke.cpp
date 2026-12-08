#include <hookstride/hookstride.hpp>

int main() {
    const hookstride::client sdk("fixture-key");
    // Link the installed target and exercise verification without a network call.
    return hookstride::verify_signature("{}", {"0", "bad"}, "fixture-secret", 0) ? 1 : 0;
}
