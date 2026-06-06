#pragma once
#include "stats.hpp"
#include <string>
#include <functional>
#include <thread>
#include <atomic>

namespace ds {

class ProxyServer {
public:
    using StatsCallback = std::function<void(const StatsEngine&)>;

    ProxyServer(int port = 9876, const std::string& upstream = "https://api.deepseek.com");
    ~ProxyServer();

    void start();
    void stop();
    bool is_running() const { return running_; }

    const StatsEngine& stats() const { return stats_; }
    StatsEngine& mutable_stats() { return stats_; }
    void set_stats_callback(StatsCallback cb) { stats_cb_ = std::move(cb); }

private:
    void accept_loop();
    void handle_client(int client_fd);
    std::string forward_request(const std::string& method, const std::string& path,
                                const std::string& headers, const std::string& body,
                                int64_t& elapsed_ms);
    uint64_t parse_usage_field(const std::string& json, const char* field) const;

    int port_;
    std::string upstream_;
    int server_fd_ = -1;
    std::atomic<bool> running_{false};
    std::thread accept_thread_;
    StatsEngine stats_;
    StatsCallback stats_cb_;
};

// Console display
void print_header(int port);
void print_stats(const StatsEngine& stats);
void print_recent(const StatsEngine& stats);

// Formatting helpers
std::string fmt(uint64_t n);
std::string fmt_cost(double n);
std::string bar(double pct, int width = 20);

} // namespace ds