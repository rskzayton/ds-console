#include "proxy.hpp"

#ifdef _WIN32
  #include <winsock2.h>
  #include <ws2tcpip.h>
  #pragma comment(lib, "ws2_32.lib")
  #define close closesocket
  using socklen_t = int;
#else
  #include <sys/socket.h>
  #include <netinet/in.h>
  #include <arpa/inet.h>
  #include <unistd.h>
#endif

#include <curl/curl.h>
#include <algorithm>
#include <cstring>
#include <iostream>
#include <sstream>
#include <iomanip>
#include <regex>

namespace ds {

// ===== ProxyServer =====

static size_t curl_write_cb(void* ptr, size_t size, size_t nmemb, void* userdata) {
    auto* buf = static_cast<std::string*>(userdata);
    buf->append(static_cast<char*>(ptr), size * nmemb);
    return size * nmemb;
}

ProxyServer::ProxyServer(int port, const std::string& upstream)
    : port_(port), upstream_(upstream) {
#ifdef _WIN32
    WSADATA wsa;
    WSAStartup(MAKEWORD(2,2), &wsa);
#endif
    curl_global_init(CURL_GLOBAL_ALL);
}

ProxyServer::~ProxyServer() {
    stop();
    curl_global_cleanup();
#ifdef _WIN32
    WSACleanup();
#endif
}

void ProxyServer::start() {
    server_fd_ = socket(AF_INET, SOCK_STREAM, 0);
    if (server_fd_ < 0) { std::cerr << "socket() failed\n"; return; }

    int opt = 1;
    setsockopt(server_fd_, SOL_SOCKET, SO_REUSEADDR, (char*)&opt, sizeof(opt));

    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_port = htons(port_);
    addr.sin_addr.s_addr = INADDR_ANY;

    if (bind(server_fd_, (sockaddr*)&addr, sizeof(addr)) < 0) {
        std::cerr << "bind() failed on port " << port_ << "\n";
        close(server_fd_); return;
    }
    if (listen(server_fd_, 10) < 0) {
        std::cerr << "listen() failed\n";
        close(server_fd_); return;
    }

    running_ = true;
    accept_thread_ = std::thread(&ProxyServer::accept_loop, this);
    std::cout << "[Proxy] listening on ::" << port_ << " -> " << upstream_ << "\n";
}

void ProxyServer::stop() {
    running_ = false;
    if (server_fd_ >= 0) { close(server_fd_); server_fd_ = -1; }
    if (accept_thread_.joinable()) accept_thread_.join();
}

void ProxyServer::accept_loop() {
    while (running_) {
        sockaddr_in client{};
        socklen_t len = sizeof(client);
        int fd = accept(server_fd_, (sockaddr*)&client, &len);
        if (fd < 0) continue;
        std::thread(&ProxyServer::handle_client, this, fd).detach();
    }
}

void ProxyServer::handle_client(int client_fd) {
    char buf[65536];
    int n = recv(client_fd, buf, sizeof(buf)-1, 0);
    if (n <= 0) { close(client_fd); return; }
    buf[n] = 0;

    std::string request(buf, n);
    // Parse first line: METHOD /path HTTP/1.1
    std::istringstream iss(request);
    std::string method, path, proto;
    iss >> method >> path >> proto;

    // Extract headers and body
    auto header_end = request.find("\r\n\r\n");
    std::string headers = (header_end != std::string::npos) ? request.substr(0, header_end) : request;
    std::string body = (header_end != std::string::npos) ? request.substr(header_end + 4) : "";

    int64_t elapsed = 0;
    std::string response = forward_request(method, path, headers, body, elapsed);

    send(client_fd, response.c_str(), response.size(), 0);
    close(client_fd);
}

std::string ProxyServer::forward_request(const std::string& method, const std::string& path,
                                          const std::string& headers, const std::string& body,
                                          int64_t& elapsed_ms) {
    auto t0 = std::chrono::steady_clock::now();

    CURL* curl = curl_easy_init();
    std::string url = upstream_ + path;
    std::string resp_body, resp_headers;

    curl_easy_setopt(curl, CURLOPT_URL, url.c_str());
    curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, curl_write_cb);
    curl_easy_setopt(curl, CURLOPT_WRITEDATA, &resp_body);
    curl_easy_setopt(curl, CURLOPT_HEADERFUNCTION, curl_write_cb);
    curl_easy_setopt(curl, CURLOPT_HEADERDATA, &resp_headers);
    curl_easy_setopt(curl, CURLOPT_TIMEOUT, 300L);
    curl_easy_setopt(curl, CURLOPT_ACCEPT_ENCODING, ""); // raw, no compression

    // Copy auth headers
    struct curl_slist* hlist = nullptr;
    std::istringstream hiss(headers);
    std::string line;
    while (std::getline(hiss, line) && line != "\r" && !line.empty()) {
        if (line.back() == '\r') line.pop_back();
        if (line.find("Host:") == 0) continue;
        auto cl = line.find(": ");
        if (cl != std::string::npos) {
            auto key = line.substr(0, cl);
            auto val = line.substr(cl + 2);
            if (key == "Content-Length" || key == "Transfer-Encoding" || key == "Connection") continue;
            hlist = curl_slist_append(hlist, (key + ": " + val).c_str());
        }
    }
    curl_easy_setopt(curl, CURLOPT_HTTPHEADER, hlist);

    if (method == "POST") {
        curl_easy_setopt(curl, CURLOPT_POSTFIELDS, body.c_str());
        curl_easy_setopt(curl, CURLOPT_POSTFIELDSIZE, (long)body.size());
    }

    CURLcode res = curl_easy_perform(curl);
    long http_code = 0;
    curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, &http_code);
    curl_easy_cleanup(curl);
    if (hlist) curl_slist_free_all(hlist);

    auto elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::steady_clock::now() - t0).count();
    elapsed_ms = elapsed;

    // Parse usage from response body
    uint64_t prompt     = parse_usage_field(resp_body, "prompt_tokens");
    uint64_t completion = parse_usage_field(resp_body, "completion_tokens");
    uint64_t cache_hit  = parse_usage_field(resp_body, "prompt_cache_hit_tokens");
    uint64_t cache_miss = parse_usage_field(resp_body, "prompt_cache_miss_tokens");

    // Also check SSE stream format
    if (prompt == 0) {
        // Parse SSE: data: {...} lines, take the last usage
        std::regex sse_re(R"(data:\s*(\{.*?\}))");
        std::sregex_iterator it(resp_body.begin(), resp_body.end(), sse_re);
        std::sregex_iterator end;
        for (; it != end; ++it) {
            auto chunk = it->str(1);
            auto p = parse_usage_field(chunk, "prompt_tokens");
            if (p > 0) prompt = p;
            auto c = parse_usage_field(chunk, "completion_tokens");
            if (c > 0) completion = c;
            auto ch = parse_usage_field(chunk, "prompt_cache_hit_tokens");
            if (ch > 0) cache_hit = ch;
            auto cm = parse_usage_field(chunk, "prompt_cache_miss_tokens");
            if (cm > 0) cache_miss = cm;
        }
    }

    // Extract model
    std::string model = "unknown";
    {
        auto pos = body.find("\"model\"");
        if (pos != std::string::npos) {
            auto start = body.find('"', pos + 7);
            auto end   = body.find('"', start + 1);
            if (start != std::string::npos && end != std::string::npos)
                model = body.substr(start + 1, end - start - 1);
        }
    }

    if (prompt > 0 || completion > 0) {
        if (cache_miss == 0 && prompt > cache_hit)
            cache_miss = prompt - cache_hit;
        stats_.record(model, prompt, completion, cache_hit, cache_miss, elapsed);
        if (stats_cb_) stats_cb_(stats_);
    }

    // Reconstruct HTTP response
    std::ostringstream oss;
    oss << "HTTP/1.1 " << http_code << " OK\r\n";
    oss << resp_headers;
    oss << "\r\n";
    oss << resp_body;
    return oss.str();
}

uint64_t ProxyServer::parse_usage_field(const std::string& json, const char* field) const {
    auto pos = json.find(std::string("\"") + field + "\"");
    if (pos == std::string::npos) return 0;
    pos = json.find(':', pos);
    if (pos == std::string::npos) return 0;
    pos++;
    while (pos < json.size() && (json[pos] == ' ' || json[pos] == '\t')) pos++;
    std::string num;
    while (pos < json.size() && (isdigit(json[pos]) || json[pos] == '.')) {
        num += json[pos++];
    }
    if (num.empty()) return 0;
    return (uint64_t)std::stod(num);
}

// ===== Console Display =====

void print_header(int port) {
    std::cout << "\033[2J\033[H"; // clear screen
    std::cout << "\033[1;36m╔══════════════════════════════════════════╗\033[0m\n";
    std::cout << "\033[1;36m║\033[0m   \033[1;37mDeepSeek API Console (C++)\033[0m          \033[1;36m║\033[0m\n";
    std::cout << "\033[1;36m╠══════════════════════════════════════════╣\033[0m\n";
    std::cout << "\033[1;36m║\033[0m   代理: \033[33m127.0.0.1:" << port << "\033[0m                       \033[1;36m║\033[0m\n";
    std::cout << "\033[1;36m╚══════════════════════════════════════════╝\033[0m\n\n";
}

void print_stats(const StatsEngine& s) {
    auto rate = s.cache_rate();
    auto color = rate >= 70 ? "\033[32m" : rate >= 30 ? "\033[33m" : "\033[31m";

    std::cout << "\033[1m请求数:\033[0m " << s.req_count()
              << "  \033[1m输入:\033[0m \033[34m" << fmt(s.total_prompt()) << "\033[0m"
              << "  \033[1m输出:\033[0m \033[35m" << fmt(s.total_completion()) << "\033[0m"
              << "  \033[1m费用:\033[0m \033[33m" << fmt_cost(s.total_cost()) << "\033[0m"
              << "  \033[1m节省:\033[0m \033[32m" << fmt_cost(s.total_saved()) << "\033[0m\n";

    std::cout << "\033[1m缓存:\033[0m 命中\033[32m" << fmt(s.total_cache_hit()) << "\033[0m"
              << "  未命中\033[31m" << fmt(s.total_cache_miss()) << "\033[0m"
              << "  命中率 " << color << (int)rate << "%\033[0m  "
              << bar(rate) << "\n";

    auto* lr = s.last_request();
    if (lr) {
        std::cout << "\n\033[1m最近:\033[0m " << lr->model
                  << "  入:" << fmt(lr->prompt_tokens)
                  << "  出:" << fmt(lr->completion_tokens)
                  << "  \033[32m命中:" << fmt(lr->cache_hit) << "\033[0m"
                  << "  耗时:" << lr->elapsed_ms << "ms"
                  << "  费用:" << fmt_cost(lr->cost) << "\n";
    }
    std::cout << std::string(72, '─') << "\n";
}

void print_recent(const StatsEngine& s) {
    auto& hist = s.recent();
    int start = std::max(0, (int)hist.size() - 10);
    std::cout << "\n\033[1m最近 10 次请求:\033[0m\n";
    for (int i = start; i < (int)hist.size(); i++) {
        auto& r = hist[i];
        auto color = r.cache_rate >= 70 ? "\033[32m" : r.cache_rate >= 30 ? "\033[33m" : "\033[31m";
        std::cout << "  #" << std::setw(3) << r.id << " " << std::setw(18) << r.model.substr(0,18)
                  << " 入:" << std::setw(7) << fmt(r.prompt_tokens)
                  << " 出:" << std::setw(7) << fmt(r.completion_tokens)
                  << " " << color << std::setw(5) << (int)r.cache_rate << "%\033[0m"
                  << " " << fmt_cost(r.cost) << "\n";
    }
}

std::string fmt(uint64_t n) {
    if (n >= 1'0000'0000) return std::to_string(n / 1'0000'0000) + "." + std::to_string((n % 1'0000'0000) / 1000'0000).substr(0,1) + "亿";
    if (n >= 1'0000) return std::to_string(n / 1'0000) + "." + std::to_string((n % 1'0000) / 1000).substr(0,1) + "万";
    return std::to_string(n);
}

std::string fmt_cost(double n) {
    char buf[32];
    snprintf(buf, sizeof(buf), n >= 1 ? "¥%.2f" : "¥%.4f", n);
    return buf;
}

std::string bar(double pct, int width) {
    int filled = (int)(pct / 100.0 * width);
    return "\033[42m" + std::string(filled, ' ') + "\033[0m\033[41m" + std::string(width - filled, ' ') + "\033[0m";
}

} // namespace ds