#include "stats.hpp"
#include <algorithm>
#include <cmath>
#include <ctime>
#include <sstream>
#include <iomanip>

namespace ds {

static std::string now_str() {
    auto t = std::time(nullptr);
    auto tm = *std::localtime(&t);
    std::ostringstream oss;
    oss << std::setfill('0') << std::setw(2) << tm.tm_hour << ":"
        << std::setw(2) << tm.tm_min << ":" << std::setw(2) << tm.tm_sec;
    return oss.str();
}

double StatsEngine::price_for(const std::string& model, const char* field) const {
    // ¥ / million tokens
    static const std::map<std::string, double> input_prices  = {{"deepseek-chat",2.0},{"deepseek-v4-pro",3.13},{"deepseek-v4-flash",1.01},{"deepseek-v3",2.0},{"deepseek-r1",4.0}};
    static const std::map<std::string, double> cache_prices  = {{"deepseek-chat",0.1},{"deepseek-v4-pro",0.026},{"deepseek-v4-flash",0.020},{"deepseek-v3",0.1},{"deepseek-r1",1.0}};
    static const std::map<std::string, double> output_prices = {{"deepseek-chat",8.0},{"deepseek-v4-pro",6.26},{"deepseek-v4-flash",2.02},{"deepseek-v3",8.0},{"deepseek-r1",16.0}};

    auto& table = (field[0]=='i') ? input_prices : (field[0]=='c') ? cache_prices : output_prices;
    for (auto& [key, price] : table) {
        if (model.find(key) != std::string::npos) return price;
    }
    return (field[0]=='i') ? 4.0 : (field[0]=='c') ? 1.0 : 16.0; // fallback
}

void StatsEngine::record(const std::string& model, uint64_t prompt, uint64_t completion,
                         uint64_t cache_hit, uint64_t cache_miss, int64_t elapsed_ms) {
    double in_price  = price_for(model, "input");
    double ch_price  = price_for(model, "cache");
    double out_price = price_for(model, "output");

    double cost = (prompt - cache_hit) / 1e6 * in_price
                + cache_hit / 1e6 * ch_price
                + completion / 1e6 * out_price;
    double saved = cache_hit / 1e6 * (in_price - ch_price);

    std::lock_guard<std::mutex> lock(mtx_);

    total_prompt_     += prompt;
    total_completion_ += completion;
    total_cache_hit_  += cache_hit;
    total_cache_miss_ += cache_miss;
    total_cost_       += cost;
    total_saved_      += saved;
    req_count_++;

    last_request_ = {
        req_count_, now_str(), model, prompt, completion,
        cache_hit, cache_miss, cost, saved,
        prompt > 0 ? (double)cache_hit / prompt * 100.0 : 0.0,
        elapsed_ms
    };
    history_.push_back(last_request_);
    if (history_.size() > 100) history_.erase(history_.begin());

    auto& ms = model_stats_[model];
    ms.requests++;
    ms.prompt     += prompt;
    ms.completion += completion;
    ms.cache_hit  += cache_hit;
    ms.cost       += cost;
}

void StatsEngine::reset() {
    std::lock_guard<std::mutex> lock(mtx_);
    total_prompt_ = total_completion_ = total_cache_hit_ = total_cache_miss_ = 0;
    total_cost_ = total_saved_ = 0.0;
    req_count_ = 0;
    last_request_ = RequestRecord{};
    history_.clear();
    model_stats_.clear();
}

// Getters
uint64_t StatsEngine::total_prompt()     const { std::lock_guard<std::mutex> l(mtx_); return total_prompt_; }
uint64_t StatsEngine::total_completion() const { std::lock_guard<std::mutex> l(mtx_); return total_completion_; }
uint64_t StatsEngine::total_cache_hit()  const { std::lock_guard<std::mutex> l(mtx_); return total_cache_hit_; }
uint64_t StatsEngine::total_cache_miss() const { std::lock_guard<std::mutex> l(mtx_); return total_cache_miss_; }
double   StatsEngine::total_cost()       const { std::lock_guard<std::mutex> l(mtx_); return total_cost_; }
double   StatsEngine::total_saved()      const { std::lock_guard<std::mutex> l(mtx_); return total_saved_; }
int      StatsEngine::req_count()        const { std::lock_guard<std::mutex> l(mtx_); return req_count_; }
double   StatsEngine::cache_rate()       const {
    std::lock_guard<std::mutex> l(mtx_);
    auto total = total_cache_hit_ + total_cache_miss_;
    return total > 0 ? (double)total_cache_hit_ / total * 100.0 : 0.0;
}
const RequestRecord* StatsEngine::last_request() const {
    std::lock_guard<std::mutex> l(mtx_);
    return req_count_ > 0 ? &last_request_ : nullptr;
}
const std::vector<RequestRecord>& StatsEngine::recent() const { return history_; }
const std::map<std::string, ModelStats>& StatsEngine::models() const { return model_stats_; }

} // namespace ds