// GDB/MI2 wire grammar for the native debugger. DebugSession already
// removed the line terminator. Paths and constants are byte strings.
#pragma once

namespace goose::mi {

struct Record {
    string token;
    char kind;
    string name;
    Json fields;
};

namespace detail {

[[noreturn]] inline void Invalid() {
    throw DebugSession::Failure { "protocol_error" };
}

struct Parser {
    string_view rest;
    size_t nodes = 0;

    bool Take(char ch) {
        if (!rest.starts_with(ch)) return false;
        rest.remove_prefix(1);
        return true;
    }

    char Next() {
        if (rest.empty()) Invalid();
        char ch = rest.front();
        rest.remove_prefix(1);
        return ch;
    }

    static bool Digit(char ch) { return ch >= '0' && ch <= '9'; }
    static bool Letter(char ch) {
        return (ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z') || ch == '_';
    }

    string_view Name() {
        auto start = rest;
        if (!Letter(Next())) Invalid();
        while (!rest.empty() && (Letter(rest.front()) || Digit(rest.front()) || rest.front() == '-'))
            rest.remove_prefix(1);
        return start.substr(0, start.size() - rest.size());
    }

    // Octal escapes encode individual bytes, not Unicode code points.
    char Escape() {
        char ch = Next();
        if (ch >= '0' && ch <= '7') {
            int byte = ch - '0';
            for (int i = 1; i < 3 && !rest.empty() && rest.front() >= '0' && rest.front() <= '7'; ++i)
                byte = 8 * byte + (Next() - '0');
            if (byte > 255) Invalid();
            return char(byte);
        }
        constexpr string_view codes = "abfnrtv\\\"'?";
        constexpr char decoded[] = "\a\b\f\n\r\t\v\\\"'?";
        auto i = codes.find(ch);
        if (i == codes.npos) Invalid();
        return decoded[i];
    }

    void Constant(string *value) {
        if (!Take('"')) Invalid();
        while (!Take('"')) {
            auto ch = Next();
            if (ch == '\\') ch = Escape();
            if (value) {
                if (ch == '\0') Invalid();
                *value += ch;
            }
        }
    }

    // A small wire value (for example {}) still allocates a full Json.
    // Bound both expansion and recursion, including list wrappers.
    Json Node(Json::Kind kind) {
        if (++nodes > 32768) Invalid();
        Json v;
        v.kind = kind;
        return v;
    }

    void Member(Json &object, int depth, set<string_view> *seen) {
        auto key = Name();
        if ((seen && !seen->insert(key).second) || !Take('=')) Invalid();
        object.obj.emplace_back(string(key), Value(depth));
    }

    void Members(Json &object, int depth) {
        set<string_view> seen;
        do { Member(object, depth, &seen); } while (Take(','));
    }

    Json Value(int depth) {
        if (depth > 64) Invalid();
        if (Take('{')) {
            auto v = Node(Json::OBJECT);
            if (!Take('}')) {
                Members(v, depth + 1);
                if (!Take('}')) Invalid();
            }
            return v;
        }
        if (Take('[')) {
            auto v = Node(Json::ARRAY);
            if (Take(']')) return v;
            // A list contains either values or results. A repeated result
            // key in [frame={...},frame={...}] is not a duplicate member.
            bool results = !rest.empty() && Letter(rest.front());
            do {
                if (results) {
                    auto entry = Node(Json::OBJECT);
                    Member(entry, depth + 1, nullptr);
                    v.arr.push_back(std::move(entry));
                } else v.arr.push_back(Value(depth + 1));
            } while (Take(','));
            if (!Take(']')) Invalid();
            return v;
        }
        auto v = Node(Json::STRING);
        Constant(&v.str);
        return v;
    }

    Record Read() {
        if (rest.size() > (1u << 20) || rest.find_first_of("\r\n\0", 0, 3) != rest.npos) Invalid();
        Record record { {}, '>', {}, Node(Json::OBJECT) };
        if (rest == "(gdb)" || rest == "(gdb) ") return record;
        while (!rest.empty() && Digit(rest.front())) record.token += Next();
        record.kind = Next();
        switch (record.kind) {
            case '~': case '&': case '@':
                if (!record.token.empty()) Invalid();
                Constant(nullptr);  // No human-readable text becomes evidence.
                break;
            case '^': case '*': case '+': case '=':
                record.name = Name();
                if (record.kind == '^' && record.name != "done" && record.name != "running" &&
                    record.name != "connected" && record.name != "error" && record.name != "exit") Invalid();
                if (Take(',')) Members(record.fields, 1);
                break;
            default: Invalid();
        }
        if (!rest.empty()) Invalid();
        return record;
    }
};

}  // namespace detail

inline Record Parse(const string &line) {
    return detail::Parser { line }.Read();
}

// One MI argument. Never pass the result through a shell or GDB's CLI.
inline string Quote(string_view path) {
    string result = "\"";
    for (char ch : path) {
        if ((uint8_t)ch < 32 || ch == 127) detail::Invalid();
        if (ch == '"' || ch == '\\') result += '\\';
        result += ch;
    }
    result += '"';
    return result;
}

}  // namespace goose::mi
