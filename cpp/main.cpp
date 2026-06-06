#include "proxy.hpp"
#include <csignal>
#include <iostream>
#include <thread>
#include <chrono>

static ds::ProxyServer* g_proxy = nullptr;

void signal_handler(int) {
    std::cout << "\n[shutdown] stopping proxy...\n";
    if (g_proxy) g_proxy->stop();
    exit(0);
}

int main(int argc, char* argv[]) {
    int port = 9876;
    std::string upstream = "https://api.deepseek.com";

    for (int i = 1; i < argc; i++) {
        std::string arg = argv[i];
        if (arg == "--port" && i+1 < argc) port = std::stoi(argv[++i]);
        else if (arg == "--upstream" && i+1 < argc) upstream = argv[++i];
        else if (arg == "--help" || arg == "-h") {
            std::cout << "DeepSeek API Console (C++)\n"
                      << "Usage: " << argv[0] << " [--port 9876] [--upstream URL]\n";
            return 0;
        }
    }

    signal(SIGINT, signal_handler);
#ifdef SIGTERM
    signal(SIGTERM, signal_handler);
#endif

    ds::ProxyServer proxy(port, upstream);
    g_proxy = &proxy;

    auto on_stats = [](const ds::StatsEngine&) {
        // Stats are printed in the main loop
    };
    proxy.set_stats_callback(on_stats);
    proxy.start();

    if (!proxy.is_running()) {
        std::cerr << "Failed to start proxy on port " << port << "\n";
        return 1;
    }

    ds::print_header(port);

    // Main display loop
    int display_count = 0;
    while (proxy.is_running()) {
        std::this_thread::sleep_for(std::chrono::milliseconds(500));
        display_count++;

        if (display_count % 4 == 0) { // every 2 seconds
            const auto& s = proxy.stats();
            if (s.req_count() > 0) {
                ds::print_stats(s);
                if (display_count % 20 == 0) { // every 10 sec
                    ds::print_recent(s);
                }
            }
        }
    }

    return 0;
}