#pragma once
#include <string>
#include <vector>
#include <map>
#include <mutex>
#include <chrono>
#include <cstdint>

namespace ds {

struct RequestRecord {
    int id;
    std::string time;
    std::string model;
    uint64_t prompt_tokens = 0;
    uint64_t completion_tokens = 0;
    uint64_t cache_hit = 0;
    uint64_t cache_miss = 0;
    double cost = 0.0;
    double saved = 0.0;
    double cache_rate = 0.0;
    int64_t elapsed_ms = 0;
};

struct ModelStats {
    int requests = 0;
    uint64_t prompt = 0;
    uint64_t completion = 0;
    uint64_t cache_hit = 0;
    double cost = 0.0;
};

class StatsEngine {
public:
    void record(const std::string& model, uint64_t prompt, uint64_t completion,
                uint64_t cache_hit, uint64_t cache_miss, int64_t elapsed_ms);
    void reset();

    // Getters (thread-safe)
    uint64_t total_prompt() const;
    uint64_t total_completion() const;
    uint64_t total_cache_hit() const;
    uint64_t total_cache_miss() const;
    double   total_cost() const;
    double   total_saved() const;
    int      req_count() const;
    double   cache_rate() const;
    const RequestRecord* last_request() const;
    const std::vector<RequestRecord>& recent() const;
    const std::map<std::string, ModelStats>& models() const;

private:
    mutable std::mutex mtx_;
    uint64_t total_prompt_ = 0, total_completion_ = 0;
    uint64_t total_cache_hit_ = 0, total_cache_miss_ = 0;
    double total_cost_ = 0.0, total_saved_ = 0.0;
    int req_count_ = 0;
    RequestRecord last_request_;
    std::vector<RequestRecord> history_;
    std::map<std::string, ModelStats> model_stats_;

    double price_for(const std::string& model, const char* field) const;
};

} // namespace ds