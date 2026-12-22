// Exercise the wire grammar independently of a host debugger.
#include "../src/includes.h"
#include "../src/utils.h"
#include "../src/lexer.h"
#include "../src/json.h"
#include "../src/process.h"
#include "../src/debug_mi_parser.h"

using namespace goose;

static void Check(bool condition, int line) {
    if (!condition) {
        fprintf(stderr, "GDB/MI parser check failed on line %d\n", line);
        exit(1);
    }
}
#define CHECK(expr) Check((expr), __LINE__)

static bool Rejected(const string &input, bool quote = false) {
    try {
        if (quote) mi::Quote(input);
        else mi::Parse(input);
    } catch (const DebugSession::Failure &e) {
        return e.outcome == "protocol_error";
    }
    return false;
}

int main() {
    auto result = mi::Parse(R"(0012^done,stack=[frame={level="0",func="area_g"},frame={level="1",func="main_g"}])");
    CHECK(result.kind == '^' && result.token == "0012" && result.name == "done");
    const auto &frames = result.fields.Arr("stack");
    CHECK(frames.size() == 2 && frames[0].obj.size() == 1 && frames[1].obj.size() == 1);
    CHECK(frames[0].Get("frame") && frames[0].Get("frame")->Str("func") == "area_g");
    CHECK(frames[1].Get("frame") && frames[1].Get("frame")->Str("level") == "1");

    auto stop = mi::Parse(R"(*stopped,reason="exited",exit-code="0174",thread-id="1")");
    CHECK(stop.kind == '*' && stop.token.empty() && stop.name == "stopped");
    CHECK(stop.fields.Str("exit-code") == "0174");
    auto other = mi::Parse(R"(4=thread-group-started,id="i1",pid="12")");
    CHECK(other.kind == '=' && other.token == "4" && other.fields.Str("pid") == "12");
    CHECK(mi::Parse("+download").kind == '+');
    for (const auto *prompt : {"(gdb)", "(gdb) "}) CHECK(mi::Parse(prompt).kind == '>');
    for (char kind : {'~', '&', '@'}) {
        auto stream = mi::Parse(string(1, kind) + R"("*stopped,\377\000\n")");
        CHECK(stream.kind == kind && stream.name.empty() && stream.fields.obj.empty());
        CHECK(mi::Parse(string(1, kind) + "\"\xff\"").kind == kind);
    }
    auto values = mi::Parse(R"(^done,list=[{},[],"",["123"],{x="a,b\"[{}]=\\"}])");
    const auto &list = values.fields.Arr("list");
    CHECK(list.size() == 5 && list[0].kind == Json::OBJECT && list[1].kind == Json::ARRAY);
    CHECK(list[2].kind == Json::STRING && list[2].str.empty() && list[3].arr.size() == 1);
    CHECK(list[3].arr.front().str == "123" && list[4].Str("x") == "a,b\"[{}]=\\");

    const string path = "/\xe4\xb8\xad 12/\"a\\b.goose";
    CHECK(mi::Quote(path) == "\"/\xe4\xb8\xad 12/\\\"a\\\\b.goose\"");
    CHECK(mi::Parse("^done,file=" + mi::Quote(path)).fields.Str("file") == path);
    CHECK(mi::Parse(R"(^done,file="/\344\270\255 12/\"a\\b.goose")").fields.Str("file") == path);
    CHECK(mi::Parse(R"(^done,x="\a\b\f\n\r\t\v\3777")").fields.Str("x") == "\a\b\f\n\r\t\v\xff" "7");
    CHECK(Rejected("a\nb", true) && Rejected(string("a\0b", 3), true));

    for (const char *bad : {
        "", "done", "(gdb)  ", "0(gdb)", "0", "0^", "0^garbage", "1~\"text\"", "=,a=\"a\"",
        "^done,", "^done,x", "^done,=\"\"", "^done,a=5", "^done a=\"x\"", " ^done", "^done\n",
        "^done,a=\"", "^done,x=\"\\", "^done,x=\"a\"b", "^done,a=\"a\",a=\"b\"",
        R"(^done,f={x="1",x="2"})", R"(^done,x=["1",f="2"])", R"(^done,x=[f="1","2"])",
        R"(^done,x="\000")", R"(^done,x="\400")", R"(^done,x="\q")", R"(^done,x="\8")",
        "^done,x=[", "^done,x={", "^done,x=[{}]^done",
    }) {
        CHECK(Rejected(bad));
    }
    CHECK(Rejected(string("^done\0", 6)));
    CHECK(Rejected("^done,x=" + string(80, '[') + string(80, ']')));
    string many = "^done,x=[";
    for (int i = 0; i < 40000; ++i) many += "\"\",";
    CHECK(Rejected(many + "\"\"]"));
    CHECK(Rejected("^done,x=\"" + string(1 << 20, 'a') + "\""));
    puts("Sunbit GDB/MI parser checks passed");
}
