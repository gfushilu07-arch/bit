// Lower a specialized coroutine to ordinary typed functions. Its constructor
// initializes the frame; each driver dispatches on the saved continuation.
// Using normal ASTs keeps aggregate layout, match results and the C ABI on
// the same paths as handwritten Sunbit state machines.
#pragma once

namespace goose {

struct CoroutineLowering {
    TypeCheck &tc;
    Ast &ast;
    FnSpec *source;
    TypeCheck::CoroutinePlan &plan;
    Line line;
    SStruct *layout;
    TypeExpr *frame;
    TypeExpr *step;
    TypeExpr *input;
    unordered_map<VarDef *, string_view> fields;
    unordered_map<VarDef *, TypeExpr *> coldslots;
    unordered_map<const Node *, string_view> operands;
    unordered_map<FnSpec *, string_view> childslots;
    vector<size_t> matchslots;
    vector<Block *> states;
    set<int> continuations;
    map<int, vector<Defer *>> suspendedcleanups;
    // Defers already registered on the source path being lowered, outer first.
    vector<Defer *> cleanups;
    size_t loopbase = 0, breakbase = 0;
    string_view breakfield;
    int valuebreak = -1, valuecontinue = -1;

    CoroutineLowering(TypeCheck &tc, FnSpec *source, TypeCheck::CoroutinePlan &plan)
        : tc(tc), ast(tc.ast), source(source), plan(plan), line(source->sf->line),
          layout(plan.frame ? plan.frame->struc->st : nullptr), frame(plan.frame),
          step(plan.step), input(plan.input) {}

    TypeExpr *Result(const vector<TypeExpr *> &returns) {
        if (returns.size() > 1) tc.Error(line, "a coroutine has one completion value");
        vector<TypeExpr *> args = { tc.Subst(source->sf->yieldtype) };
        if (!returns.empty()) args.push_back(tc.Subst(returns.front()));
        for (auto t : args) CheckStored(t, line);
        return ast.EnumOf(returns.empty() ? ast.coroiteration : ast.corostep, std::move(args), false, line);
    }

    // Establish the caller's obligation even when the cold frame is never
    // resumed. A defer after the final yield or inside a completed inner
    // block belongs to that synchronous invocation alone.
    bool SuspendsWithDefer(Node *n, bool registered = false) {
        if (!n || Is<FnDecl>(n) || Is<FunVal>(n) || Is<Defer>(n)) return false;
        if (Is<Yield>(n)) return registered;
        if (auto b = Is<Block>(n)) {
            for (auto s : b->stmts) {
                if (Is<Defer>(s)) registered = true;
                else if (SuspendsWithDefer(s, registered)) return true;
            }
            return SuspendsWithDefer(b->tail, registered);
        }
        bool found = false;
        n->Children([&](Node *child) { if (!found) found = SuspendsWithDefer(child, registered); });
        return found;
    }

    void Declare() {
        layout = new SStruct();
        ast.structs.push_back(layout);
        layout->coroframe = source;
        layout->line = layout->end = line;
        layout->name = layout->qname = ast.Intern(cat("#coroutine", ast.structs.size()));
        plan.frame = frame = ast.StructOf(layout, {}, line);
        if (source->sf->isasync && ast.taskmodule < 0)
            tc.Error(line, "async fn requires import task from the standard library");
        if (source->sf->isasync || any_of(source->argtypes.begin(), source->argtypes.end(), IsOwnedHandle) ||
            SuspendsWithDefer(source->sf->body)) {
            layout->driverref = ast.RefTo(frame, line);
            ast.hasresources = true;
        }
        AddField(CoroutinePC, ast.inttypes[IS_I64], line);
        TypeCheck::Saved<decltype(tc.extrabindings)> bindings(tc.extrabindings, &source->bindings);
        plan.input = input = source->sf->receivetype ? tc.Subst(source->sf->receivetype) : nullptr;
        if (input) CheckStored(input, line);
        plan.step = step = Result(source->sf->rets);
        for (size_t i = 0; i < source->argtypes.size(); ++i)
            if (IsHandleBundle(source->argtypes[i]))
                tc.Error(source->sf->params[i].line, "unpack resource fields before passing them to a cold coroutine");
        auto ctor = Function({}, ast.Intern(cat("#create", ast.structs.size())), frame);
        plan.constructor = ctor;
        ctor->corosource = source->sf;
        auto lit = ast.New<StructLit>(line, frame);
        lit->inits.push_back({ CoroutinePC, Int(line, 0) });
        for (size_t i = 0; i < source->argtypes.size(); ++i) {
            auto &p = source->sf->params[i];
            auto t = source->argtypes[i];
            if (!IsOwnedHandle(t) && !tc.CoroutineStaticSlice(t, plan.args[i])) CheckStored(t, p.line);
            auto field = ast.Intern(cat("#slot", i));
            AddField(field, t, p.line);
            ctor->params.push_back({ p.name, p.line, t });
            Node *value = Id(p.line, p.name);
            if (IsOwnedHandle(t)) value = ast.New<Take>(p.line, value);
            lit->inits.push_back({ field, value });
        }
        ctor->body->stmts.push_back(Ret(line, lit));
        plan.resume = DeclareDriver(source->sf->isasync ? "poll" : "resume", false);
        if (input) plan.start = DeclareDriver("start", true);
        if (layout->driverref) {
            plan.close = Function(source->sf->isasync ? "task" : "coro",
                                  source->sf->isasync ? "dispose" : "close", nullptr);
            plan.close->corodriver = source;
            plan.close->params.push_back({ "#frame", line, frame, nullptr, true });
            ast.NS(plan.close->ns).functionmap[plan.close->name].push_back(plan.close);
        }
    }

    void CheckStored(TypeExpr *t, Line at) {
        if (IsHandleBundle(t)) tc.Error(at, "unpack resource fields before storing them in a coroutine frame");
        if (tc.ClassOf(t) != SC_FIXED || !tc.IsFlat(t))
            tc.Error(at, "a value stored across a suspension must be fixed-size and contain no borrow");
    }

    void AddField(string_view name, TypeExpr *t, Line at) {
        tc.ValidateType(t, at, IsResource(t) || IsGroup(t) ? VT_LOCAL : VT_FIELD);
        if (auto empty = tc.ZeroSizeKind(t))
            tc.Error(at, cat("a coroutine frame field cannot be ", empty, ": ", tc.TypeStr(t)));
        auto &field = layout->fields.emplace_back();
        field.name = name;
        field.type = t;
        field.line = at;
        // A cold constructor can have been checked before the first drive.
        // Suspension slots append fixed, validated types after its arguments.
        for (auto inst : layout->insts) inst->ftypes.push_back(t);
    }

    void Allocate(VarDef *v) {
        auto storage = v->type;
        if (IsOwnedFrame(v->type) && source->sf->isasync && v->type->struc->st->coroframe->sf->isasync) {
            auto child = v->type->struc->st->coroframe;
            auto &called = tc.coroutines.at(child);
            if (called.checking || tc.HasAwaitPath(child, source)) {
                // A cold operation consists solely of its evaluated arguments
                // and entry PC. Storing its eventual full activation here
                // would make the enclosing C struct contain itself.
                if (!called.cold) {
                    auto st = new SStruct();
                    ast.structs.push_back(st);
                    st->coldargs = true;
                    st->line = st->end = child->sf->line;
                    st->name = st->qname = ast.Intern(cat("#cold", ast.structs.size()));
                    auto &original = v->type->struc->st->fields;
                    st->fields.assign(original.begin(), original.begin() + 1 + child->argtypes.size());
                    called.cold = ast.StructOf(st, {}, st->line);
                }
                coldslots[v] = storage = called.cold;
            } else tc.FinishCoroutine(child);
        } else if (!IsOwnedHandle(v->type) && !IsOwnedResult(v->type) && !IsGroupHandle(v->type) &&
                   !tc.CoroutineStaticSlice(v->type, v->ref)) {
            // Internal dispatch states can share a poll. Yield::Check already
            // requires local bundles to be consumed before an actual suspension.
            if (!IsHandleBundle(v->type)) CheckStored(v->type, v->line);
        }
        auto name = ast.Intern(cat("#slot", fields.size()));
        fields.emplace(v, name);
        AddField(name, storage, v->line);
    }

    Node *PackCold(Line l, VarDef *v, Node *value) {
        auto it = coldslots.find(v);
        if (it == coldslots.end()) return value;
        auto pack = ast.New<Call>(l, Id(l, "task::pack_cold"));
        pack->tyargs = {v->type, it->second};
        pack->scopeop = true;
        pack->args.push_back(value);
        return pack;
    }

    bool ContainsTransfer(Node *n, bool include_admission = false) {
        if (!n || Is<FnDecl>(n) || Is<FunVal>(n) || operands.count(n)) return false;
        if (auto c = Is<Call>(n); c && c->spec) {
            auto sf = c->spec->sf;
            if (tc.TaskFailure(sf) || (include_admission && tc.TaskAdmission(sf)))
                return true;
        }
        if (Is<Yield>(n) || Is<Return>(n) || Is<Break>(n) || Is<Continue>(n)) return true;
        bool found = false;
        n->Children([&](Node *child) { if (!found) found = ContainsTransfer(child, include_admission); });
        return found;
    }

    bool IsSynchRegion(Node *n) {
        return (Is<Block>(n) || Is<ForLoop>(n) || Is<While>(n) || Is<IfExpr>(n) ||
                Is<LoopExpr>(n) || Is<EarlyBlock>(n) || Is<MatchExpr>(n)) && !ContainsTransfer(n, true);
    }

    void Collect(Node *n) {
        if (!n) return;
        if (Is<Defer>(n)) return;  // Cleanup locals are private to that synchronous invocation.
        if (IsSynchRegion(n)) return;
        if (auto loop = Is<ForLoop>(n)) {
            if (loop->byref) tc.Error(loop, "a reference iteration variable cannot cross yield");
            Allocate(loop->vdef);
            if (loop->idxdef) Allocate(loop->idxdef);
        }
        if (auto m = Is<MatchExpr>(n)) {
            for (auto &arm : m->arms) {
                if (!arm.binder) continue;
                auto t = arm.binder->type;
                // A plain payload used entirely by one synchronous arm lives
                // in the dispatch invocation, including its lexical defers.
                if (!arm.pat.byref && !IsResource(t) && tc.ClassOf(t) == SC_FIXED &&
                    tc.IsFlat(t) && !ContainsTransfer(arm.body, true)) continue;
                Allocate(arm.binder);
            }
        }
        if (auto v = Is<VarDecl>(n))
            for (auto d : v->defs) Allocate(d);
        if (Is<FnDecl>(n) || Is<FunVal>(n)) return;
        n->Children([&](Node *child) { Collect(child); });
    }

    Ident *Id(Line l, string_view name) { return ast.New<Ident>(l, name); }
    Node *FieldAt(Line l, string_view name) {
        return ast.New<Dot>(l, Id(l, "#frame"), name);
    }
    IntLit *Int(Line l, int i) { return ast.New<IntLit>(l, i); }
    Node *Write(Line l, Node *where, Node *what) {
        return ast.New<Assign>(l, T_ASSIGN, where, what);
    }
    Call *CallName(Line l, string_view name, vector<Node *> args) {
        auto c = ast.New<Call>(l, Id(l, name));
        c->intrinsic = true;
        c->args = std::move(args);
        return c;
    }
    Return *Ret(Line l, Node *v) {
        auto ret = ast.New<Return>(l);
        ret->vals.push_back(v);
        return ret;
    }
    Node *Event(Line l, int index, Node *value) {
        auto &variant = step->enu->en->variants[index];
        auto lit = ast.New<StructLit>(l, ast.VariantTypeOf(step, &variant, l));
        if (value) lit->inits.push_back({ "value", value });
        return lit;
    }

    int State(Line l) {
        states.push_back(ast.New<Block>(l));
        return int(states.size()) - 1;
    }

    Node *Copy(Node *n) {
        if (ContainsTransfer(n))
            tc.Error(n, "yield or return inside this operand needs a separate statement");
        return n->Clone(ast);
    }

    Node *Transition(Line l, int state) {
        return Write(l, Id(l, "#state"), Int(l, state));
    }

    void RegisterCleanups(Block *b, const vector<Defer *> &pending, size_t base) {
        // The group closes its children before this scope's user defers.
        // Inner groups and an outstanding direct await remain deeper still.
        Defer *group = nullptr;
        for (size_t i = base; i < pending.size(); ++i) {
            auto d = pending[i];
            auto c = d->body->stmts.size() == 1 ? Is<Call>(d->body->stmts.front()) : nullptr;
            if (c && (c->scopeop || c->taskdriver) && group) {
                b->stmts.push_back(group->Clone(ast));
                group = nullptr;
            }
            if (c && c->scopeop) group = d;
            else b->stmts.push_back(d->Clone(ast));
        }
        if (group) b->stmts.push_back(group->Clone(ast));
    }
    void AppendCleanups(Block *b, size_t base) {
        if (cleanups.size() == base) return;
        // End a real defer scope at this exit, preserving the ordinary
        // type checks, reverse execution order and nested cleanup semantics.
        auto exit = ast.New<Block>(b->line);
        RegisterCleanups(exit, cleanups, base);
        b->stmts.push_back(exit);
    }

    int Leave(Line l, size_t base, int next) {
        if (base == cleanups.size()) return next;
        int k = State(l);
        AppendCleanups(states[k], base);
        if (source->sf->isasync && any_of(cleanups.begin() + base, cleanups.end(), [](Defer *d) {
            auto c = d->body->stmts.size() == 1 ? Is<Call>(d->body->stmts.front()) : nullptr;
            return c && c->scopeop;
        })) {
            // A break or continue can leave a cancelled group before its
            // implicit end wait. Only the still-enclosing cleanups are live.
            int resume = State(l);
            states[resume]->stmts.push_back(Transition(l, next));
            suspendedcleanups[resume] = vector<Defer *>(cleanups.begin(), cleanups.begin() + base);
            continuations.insert(resume);
            states[k]->stmts.push_back(StopAtWait(l, resume));
        }
        states[k]->stmts.push_back(Transition(l, next));
        return k;
    }

    void MarkTaskSite(Block *b, Line l) {
        // Adapters in the standard library preserve the user's await site.
        if (!source->sf->isasync || l.fileidx < 0 || ast.StdlibFile(l.fileidx)) return;
        auto c = ast.New<Call>(l, Id(l, "task::source_site"));
        c->scopeop = true;
        b->stmts.push_back(c);
    }

    int Deliver(Line l, int tag, Node *value, int continuation) {
        int k = State(l);
        auto b = states[k];
        if (tag == 0 && continuation != CoroutineDone) MarkTaskSite(b, l);
        // User code evaluating the result may call back into this driver.
        // Publish the suspended/done state only when the result exists.
        auto result = ast.New<VarDecl>(l, false);
        result->names.push_back("#event");
        result->type = step;
        result->inits.push_back(Event(l, tag, value ? Copy(value) : nullptr));
        b->stmts.push_back(result);
        if (continuation == CoroutineDone) AppendCleanups(b, 0);
        b->stmts.push_back(Write(l, FieldAt(l, CoroutinePC), Int(l, continuation)));
        b->stmts.push_back(Ret(l, Id(l, "#event")));
        return k;
    }

    bool AwaitsChild(Yield *y) {
        return y && y->awaits && y->value->exprtype && IsCoroutineFrame(y->value->exprtype);
    }
    // If cancellation is already visible, publish a removable wait before
    // entering another cold body or resuming the caller of a finished one.
    Node *StopAtWait(Line l, int pc) {
        auto cancelled = ast.New<Call>(l, Id(l, "task::interrupted"));
        cancelled->scopeop = true;
        auto stop = ast.New<Block>(l);
        stop->stmts.push_back(Write(l, FieldAt(l, CoroutinePC), Int(l, pc)));
        auto signal = ast.New<Call>(l, Id(l, "task::checkpoint"));
        signal->scopeop = true;
        stop->stmts.push_back(Ret(l, Event(l, 0, signal)));
        return ast.New<IfExpr>(l, cancelled, stop, nullptr);
    }

    // A pending child is part of this activation. Each parent poll polls it
    // once and forwards its wait to the executor. Its slot is initialized
    // only on first entry; closing at the poll label unwinds child first.
    int AwaitChild(Yield *y, Node *target, int next) {
        auto l = y->line;
        auto childtype = y->value->exprtype;
        auto &child = tc.coroutines.at(childtype->struc->st->coroframe);
        if (y->indirect) {
            auto result = child.step->enu->args.size() == 2 ? child.step->enu->args[1] :
                          ast.EnumOf(ast.LookupEnum("task::Unit", {}), {}, false, l);
            int resume = State(l);
            continuations.insert(resume);
            suspendedcleanups[resume] = cleanups;
            auto receive = ast.New<Call>(l, Id(l, target ? "task::call_result" : "task::ignore_call_result"));
            receive->scopeop = true;
            if (target) receive->tyargs.push_back(result);
            states[resume]->stmts.push_back(StopAtWait(l, resume));
            states[resume]->stmts.push_back(target ? Write(l, target, receive) : static_cast<Node *>(receive));
            states[resume]->stmts.push_back(Transition(l, next));
            auto push = ast.New<Call>(l, Id(l, "task::push_call"));
            push->scopeop = true;
            push->tyargs = {childtype, result};
            push->args.push_back(Copy(y->value));
            return Deliver(l, 0, push, resume);
        }
        // This parent polls one inline child at a time. Its poll PC selects
        // that child's close on cancellation; normal completion closes it
        // before control can reach another await. Named cold tasks live in
        // their own fields until transferred here.
        auto &slot = childslots[childtype->struc->st->coroframe];
        if (slot.empty()) {
            slot = ast.Intern(cat("#child", layout->fields.size()));
            AddField(slot, childtype, l);
        }
        auto drive = [&](SFunction *fn, bool consume) {
            auto c = ast.New<Call>(l, Id(l, fn->qname));
            c->taskdriver = fn;
            Node *storage = FieldAt(l, slot);
            c->args.push_back(consume ? ast.New<Take>(l, storage) : storage);
            return c;
        };
        int start = State(l), poll = State(l);
        states[start]->stmts.push_back(Write(l, FieldAt(l, slot), Copy(y->value)));
        states[start]->stmts.push_back(Transition(l, poll));
        auto match = ast.New<MatchExpr>(l, drive(child.resume, false));
        auto arm = [&](string_view tag, string_view binding) {
            auto &a = match->arms.emplace_back();
            a.pat.kind = P_LIST;
            a.pat.items.push_back({Id(l, tag)});
            a.pat.binder = binding;
            a.pat.binderline = l;
            auto b = ast.New<Block>(l);
            a.body = b;
            return b;
        };
        auto pending = arm("Yield", "#pending");
        pending->stmts.push_back(Write(l, FieldAt(l, CoroutinePC), Int(l, poll)));
        pending->stmts.push_back(Ret(l, Event(l, 0, ast.New<Dot>(l, Id(l, "#pending"), "value"))));
        auto done = arm("Done", target ? "#completed" : "");
        done->stmts.push_back(StopAtWait(l, poll));
        if (target) {
            Node *result = ast.New<Dot>(l, Id(l, "#completed"), "value");
            if (IsNetResult(y->exprtype)) {
                bool listener = tc.NetFunction(childtype->struc->st->coroframe->sf, "listening");
                auto complete = ast.New<Call>(l, Id(l, listener ? "net::finish_listener" : "net::finish_socket"));
                complete->scopeop = true;
                complete->args.push_back(result);
                result = complete;
            } else if (IsOpenResult(y->exprtype)) {
                auto complete = ast.New<Call>(l, Id(l, y->exprtype->enu->en->name == "CreateResult" ? "file::finish_create" : "file::finish_open"));
                complete->scopeop = true;
                complete->args.push_back(result);
                result = complete;
            } else if (IsOwnedChannelResult(y->exprtype)) {
                auto fn = y->exprtype->enu->en->name == "SendResult" ? "channel::finish_reader_send" : "channel::finish_reader_recv";
                auto complete = ast.New<Call>(l, Id(l, fn));
                complete->scopeop = true;
                complete->args.push_back(result);
                result = complete;
            }
            done->stmts.push_back(Write(l, target, result));
        }
        auto childfn = childtype->struc->st->coroframe->sf;
        if (tc.NetFunction(childfn, "writing") || tc.NetFunction(childfn, "writing_all") ||
            tc.IOFunction(childfn, "writing")) {
            auto delivered = ast.New<Call>(l, Id(l, tc.IOFunction(childfn) ? "io::write_delivered" : "net::write_delivered"));
            delivered->scopeop = true;
            done->stmts.push_back(delivered);
        }
        done->stmts.push_back(drive(child.close, true));
        done->stmts.push_back(Transition(l, next));
        MarkTaskSite(states[poll], l);
        states[poll]->stmts.push_back(StopAtWait(l, poll));
        states[poll]->stmts.push_back(match);
        continuations.insert(poll);
        auto &registered = suspendedcleanups[poll];
        registered = cleanups;
        auto cleanup = ast.New<Block>(l);
        cleanup->stmts.push_back(drive(child.close, true));
        registered.push_back(ast.New<Defer>(l, cleanup));
        return start;
    }

    int Suspend(Yield *y, int next) {
        if (AwaitsChild(y)) return AwaitChild(y, nullptr, next);
        if (plan.close) {
            auto existing = suspendedcleanups.find(next);
            if (existing != suspendedcleanups.end() && existing->second != cleanups) {
                auto alias = State(y->line);
                states[alias]->stmts.push_back(Transition(y->line, next));
                next = alias;
            }
            suspendedcleanups.emplace(next, cleanups);
        } else if (!cleanups.empty()) {
            tc.Error(y, "this specialization needs a coroutine frame with registered cleanup");
        }
        continuations.insert(next);
        if (source->sf->streamitem && !y->awaits) {
            auto emit = ast.New<Call>(y->line, Id(y->line, "task::emit_item"));
            emit->scopeop = true;
            emit->tyargs.push_back(tc.Subst(source->sf->streamitem));
            auto child = Is<Yield>(y->value);
            if (AwaitsChild(child)) {
                auto slot = Scratch(child->exprtype, y->line);
                emit->args.push_back(FieldAt(y->line, slot));
                return AwaitChild(child, FieldAt(y->line, slot), Deliver(y->line, 0, emit, next));
            }
            emit->args.push_back(y->value);
            return Deliver(y->line, 0, emit, next);
        }
        return Deliver(y->line, 0, y->value, next);
    }
    int Finish(Line l, Node *value) {
        if (auto y = Is<Yield>(value); AwaitsChild(y)) {
            auto slot = Scratch(y->exprtype, l);
            return PrepareValue(y->value, [&] { return AwaitChild(y, FieldAt(l, slot), Deliver(l, 1, FieldAt(l, slot), CoroutineDone)); });
        }
        return PrepareValue(value, [&] { return Deliver(l, 1, value, CoroutineDone); });
    }

    int LowerBlock(Block *b, int next, int onbreak, int oncontinue, bool functionbody = false, string_view result = {}) {
        TypeCheck::Saved<int> breaks(valuebreak, onbreak), continues(valuecontinue, oncontinue);
        if (!functionbody && result.empty() && !ContainsTransfer(b, true)) {
            int k = State(b->line);
            states[k]->stmts.push_back(Copy(b));
            states[k]->stmts.push_back(Transition(b->line, next));
            return k;
        }
        auto base = cleanups.size();
        for (auto n : b->stmts)
            if (auto d = Is<Defer>(n)) cleanups.push_back(d);
        if (functionbody && !source->rets.empty() && b->tail &&
            b->tail->exprtype && b->tail->exprtype->kind != TY_VOID) {
            next = Finish(b->tail->line, b->tail);
        } else {
            next = Leave(b->line, base, next);
            if (b->tail) next = result.empty() ? Lower(b->tail, next, onbreak, oncontinue) : StoreValue(b->tail, result, next);
        }
        // Reverse construction gives each exit exactly the registrations that
        // execution has passed. Entering a loop iteration starts a new block.
        for (auto i = b->stmts.rbegin(); i != b->stmts.rend(); ++i) {
            if (Is<Defer>(*i)) cleanups.pop_back();
            else next = Lower(*i, next, onbreak, oncontinue);
        }
        return next;
    }

    int LowerLoopBody(Block *b, int repeat, int done, string_view result = {}) {
        TypeCheck::Saved<size_t> entering(loopbase, cleanups.size()), breaking(breakbase, cleanups.size());
        TypeCheck::Saved<string_view> target(breakfield, result);
        return LowerBlock(b, repeat, done, repeat);
    }

    int LowerLoop(LoopExpr *loop, int next, string_view result = {}) {
        int head = State(loop->line);
        auto entry = LowerLoopBody(loop->body, head, next, result);
        states[head]->stmts.push_back(Transition(loop->line, entry));
        return head;
    }

    int LowerEarly(EarlyBlock *block, int next, int oncontinue, string_view result = {}) {
        TypeCheck::Saved<size_t> breaking(breakbase, cleanups.size());
        TypeCheck::Saved<string_view> target(breakfield, result);
        return LowerBlock(block->body, next, next, oncontinue, false, result);
    }

    Node *Branch(Line l, Node *test, int yes, int no) {
        auto branch = ast.New<IfExpr>(l, test, ast.New<Block>(l), ast.New<Block>(l));
        branch->thenb->stmts.push_back(Transition(l, yes));
        Is<Block>(branch->elseb)->stmts.push_back(Transition(l, no));
        return branch;
    }

    string_view Scratch(TypeExpr *t, Line l) {
        if (!IsOwnedResult(t)) CheckStored(t, l);
        auto name = ast.Intern(cat("#scratch", layout->fields.size()));
        AddField(name, t, l);
        return name;
    }

    // The dispatch consumes the scrutinee before entering any suspending
    // arm. Its by-value binder, including one used by defer, has separate
    // storage. An ordinary expression result can still be live here.
    string_view MatchScratch(TypeExpr *t, Line l) {
        if (!tc.IsFlat(t)) return Scratch(t, l);
        for (auto i : matchslots)
            if (tc.TypeEq(layout->fields[i].type, t)) return layout->fields[i].name;
        auto slot = Scratch(t, l);
        matchslots.push_back(layout->fields.size() - 1);
        return slot;
    }

    bool HasAwait(Node *n) {
        if (!n || operands.count(n) || Is<FnDecl>(n) || Is<FunVal>(n)) return false;
        if (auto y = Is<Yield>(n); y && y->awaits) return true;
        bool found = false;
        n->Children([&](Node *child) { if (!found) found = HasAwait(child); });
        return found;
    }

    struct SavedOperand {
        Node *value;
        string_view field;  // Empty for a bounds check on a captured location.
    };

    void SaveOperand(Node *value, vector<SavedOperand> &saved, TypeExpr *as = nullptr) {
        auto field = Scratch(as ? as : value->exprtype, value->line);
        operands.emplace(value, field);
        saved.push_back({value, field});
    }

    // A suspended task can reconstruct a fixed location from its original
    // variable and checked indices. Never substitute a copy of its contents.
    void SavePlace(Node *place, vector<SavedOperand> &saved) {
        if (auto id = Is<Ident>(place); id && id->vdef && id->vdef->type->kind != TY_REF) return;
        if (auto d = Is<Dot>(place); d && d->IsField() && d->obj->exprtype && d->obj->exprtype->kind != TY_REF) {
            SavePlace(d->obj, saved);
            return;
        }
        if (auto ix = Is<Index>(place); ix && ix->obj->exprtype && IsArrayKind(ix->obj->exprtype, A_FIXED)) {
            SavePlace(ix->obj, saved);
            SaveOperand(ix->idx, saved);
            saved.push_back({ix, {}});
            return;
        }
        tc.Error(place, "a location held across await must belong to fixed storage");
    }

    int EvaluateSaved(const vector<SavedOperand> &saved, int next) {
        for (auto it = saved.rbegin(); it != saved.rend(); ++it) {
            auto [v, field] = *it;
            if (field.empty()) {
                int check = State(v->line);
                states[check]->stmts.push_back(Copy(v));
                states[check]->stmts.push_back(Transition(v->line, next));
                next = check;
            } else {
                operands.erase(v);
                next = StoreValue(v, field, next);
            }
        }
        return next;
    }

    void SavePrefix(Node *parent, Node *n, TypeCheck::HoldKind hold, size_t index, vector<SavedOperand> &saved) {
        if (auto call = Is<Call>(parent); call && hold == TypeCheck::HK_NONE) {
            auto rendered = index - (call->builtin == B_FORMAT ? 1 : 0);
            if (rendered < call->fmtcontexts.size() && !call->fmtcontexts[rendered]->fmtspecs.empty())
                tc.Error(n, "render this argument before awaiting a later argument");
        }
        if (Is<IntLit>(n) || Is<FltLit>(n) || Is<BoolLit>(n) || Is<StrLit>(n) ||
            Is<NullLit>(n) || Is<FunVal>(n) || Is<ConstQuery>(n)) return;
        auto t = n->exprtype;
        if (!t) tc.Error(n, "this operand cannot be held across await");
        if (hold == TypeCheck::HK_NONE && t->kind == TY_REF) {
            // Rendering reads through a plain reference before the next
            // argument runs. Save that pointee, not an alias to its later value.
            if (!IsPlainRef(t) || tc.ClassOf(t->ref->sub) != SC_FIXED || !tc.IsFlat(t->ref->sub))
                tc.Error(n, "render this argument before awaiting a later argument");
            SaveOperand(n, saved, t->ref->sub);
            return;
        }
        if (auto u = Is<Unary>(n); u && u->op == T_BITAND && hold != TypeCheck::HK_NONE) {
            SavePlace(u->child, saved);
            return;
        }
        auto id = Is<Ident>(n);
        if (hold != TypeCheck::HK_NONE && id && id->vdef && !id->vdef->isvar && tc.CoroutineStaticSlice(t, id->vdef->ref)) return;
        // A slice parameter may have adapted an entire fixed array in place.
        // Recover its declared storage type before deciding to save the view.
        TypeExpr *storage = nullptr;
        if (t->kind == TY_SLICE && hold != TypeCheck::HK_NONE) {
            if (id && id->vdef) storage = id->vdef->type;
            else if (auto d = Is<Dot>(n)) storage = FieldTypeOf(d);
            else if (auto ix = Is<Index>(n); ix && IsArrayKind(ix->obj->exprtype, A_FIXED))
                storage = ix->obj->exprtype->arr->sub;
        }
        bool arrayview = storage && IsArrayKind(storage, A_FIXED);
        if (arrayview || hold == TypeCheck::HK_ELEMS || hold == TypeCheck::HK_RECEIVER) {
            Node *root = n;
            for (;;) {
                if (auto d = Is<Dot>(root); d && d->IsField()) root = d->obj;
                else if (auto ix = Is<Index>(root)) root = ix->obj;
                else break;
            }
            if (Is<Ident>(root) && Is<Ident>(root)->vdef) {
                if (!arrayview && !IsArrayKind(t, A_FIXED))
                    tc.Error(n, "this view or location cannot be held across await");
                SavePlace(n, saved);
                return;
            }
        }
        if (IsResource(t) || tc.HoldsRelRef(t))
            tc.Error(n, "an owning or self-referential operand cannot be held across await");
        SaveOperand(n, saved);
    }

    // Build the consumer with already-evaluated operands substituted by frame
    // slots. Build their producers backwards so execution remains left to right.
    int EagerOperands(Node *n, const function<int()> &use) {
        vector<pair<Node *, TypeCheck::HoldKind>> args;
        tc.ForOperands(n, [&](Node *v, TypeCheck::HoldKind hold) { args.emplace_back(v, hold); });
        if (auto range = Is<RangeExpr>(n)) args = {{range->lo, TypeCheck::HK_VALUE}, {range->hi, TypeCheck::HK_VALUE}};
        while (!args.empty() && !HasAwait(args.back().first)) args.pop_back();
        if (args.empty()) tc.Error(n, "this expression does not support a nested await");
        // format writes to the caller's buffer as it renders each value.
        // Even a literal prefix must be visible to the next child and to
        // cancellation cleanup. Saving only the value delays that write.
        if (auto call = Is<Call>(n); call && call->builtin == B_FORMAT && args.size() > 2)
            tc.Error(args[1].first, "append this argument before awaiting a later argument: split the format call");
        auto last = args.back().first;
        args.pop_back();
        vector<SavedOperand> saved;
        for (size_t i = 0; i < args.size(); ++i) SavePrefix(n, args[i].first, args[i].second, i, saved);
        return EvaluateSaved(saved, PrepareValue(last, use));
    }

    int TestValue(Node *cond, int yes, int no) {
        return PrepareValue(cond, [&] {
            int k = State(cond->line);
            states[k]->stmts.push_back(Branch(cond->line, Copy(cond), yes, no));
            return k;
        });
    }

    int StoreValue(Node *value, string_view field, int next) {
        auto l = value->line;
        if (Is<Return>(value) || Is<Continue>(value) || Is<Break>(value))
            return Lower(value, next, valuebreak, valuecontinue);
        if (auto loop = Is<LoopExpr>(value); loop && ContainsTransfer(loop, true))
            return LowerLoop(loop, next, field);
        if (auto early = Is<EarlyBlock>(value); early && ContainsTransfer(early, true))
            return LowerEarly(early, next, valuecontinue, field);
        if (auto b = Is<Block>(value); b && ContainsTransfer(b, true))
            return LowerBlock(b, next, valuebreak, valuecontinue, false, field);
        if (auto branch = Is<IfExpr>(value); branch && ContainsTransfer(branch, true)) {
            auto yes = StoreValue(branch->thenb, field, next);
            auto no = branch->elseb ? StoreValue(branch->elseb, field, next) : next;
            return TestValue(branch->cond, yes, no);
        }
        if (auto m = Is<MatchExpr>(value); m && ContainsTransfer(m, true))
            return LowerMatch(m, next, valuebreak, valuecontinue, field);
        if (auto y = Is<Yield>(value); AwaitsChild(y))
            return PrepareValue(y->value, [&] { return AwaitChild(y, FieldAt(l, field), next); });
        return PrepareValue(value, [&] {
            int k = State(l);
            bool admission = ContainsTransfer(value, true);
            auto b = states[k];
            if (admission) MarkTaskSite(b, l);
            b->stmts.push_back(Write(l, FieldAt(l, field), Copy(value)));
            b->stmts.push_back(admission ? AfterAdmission(l, next) : Transition(l, next));
            return k;
        });
    }

    int PrepareValue(Node *n, const function<int()> &use) {
        if (!HasAwait(n)) return use();
        auto y = Is<Yield>(n);
        auto binary = Is<Binary>(n);
        bool lazy = binary && (binary->op == T_ANDAND || binary->op == T_OROR);
        if (!y && !lazy && !Is<IfExpr>(n) && !Is<Block>(n) && !Is<MatchExpr>(n) && !Is<LoopExpr>(n) && !Is<EarlyBlock>(n))
            return EagerOperands(n, use);
        if (y && (!AwaitsChild(y) || !y->exprtype || y->exprtype->kind == TY_VOID))
            tc.Error(y, "an await used as an operand must produce a value");
        if (IsResource(n->exprtype)) tc.Error(n, "consume an owning await result directly before combining values");
        auto field = Scratch(n->exprtype, n->line);
        operands.emplace(n, field);
        int next = use();
        operands.erase(n);
        if (lazy) {
            auto truth = [&](bool v) {
                int k = State(n->line);
                states[k]->stmts.push_back(Write(n->line, FieldAt(n->line, field), ast.New<BoolLit>(n->line, v)));
                states[k]->stmts.push_back(Transition(n->line, next));
                return k;
            };
            int yes = truth(true), no = truth(false);
            int right = TestValue(binary->right, yes, no);
            return binary->op == T_OROR ? TestValue(binary->left, yes, right) : TestValue(binary->left, right, no);
        }
        return StoreValue(n, field, next);
    }

    int AwaitAssignment(Assign *a, int next) {
        auto l = a->line;
        vector<SavedOperand> saved;
        SavePlace(a->lval, saved);
        if (!a->lval->exprtype || tc.ClassOf(a->lval->exprtype) != SC_FIXED || a->lval->exprtype->kind == TY_REF)
            tc.Error(a->lval, "assign a fixed value when the right-hand side suspends");
        auto assign = [&] {
            if (a->op == T_ASSIGN || a->op == T_DOTASSIGN) {
                if (auto wait = Is<Yield>(a->rhs); AwaitsChild(wait))
                    return PrepareValue(wait->value, [&] { return AwaitChild(wait, Copy(a->lval), next); });
                return PrepareValue(a->rhs, [&] {
                    int k = State(l);
                    states[k]->stmts.push_back(Copy(a));
                    states[k]->stmts.push_back(Transition(l, next));
                    return k;
                });
            }

            auto field = Scratch(a->lval->exprtype, l);
            int apply = PrepareValue(a->rhs, [&] {
                int k = State(l);
                states[k]->stmts.push_back(ast.New<Assign>(l, a->op, FieldAt(l, field), Copy(a->rhs)));
                states[k]->stmts.push_back(Write(l, Copy(a->lval), FieldAt(l, field)));
                states[k]->stmts.push_back(Transition(l, next));
                return k;
            });
            return StoreValue(a->lval, field, apply);
        };
        return EvaluateSaved(saved, assign());
    }

    int LowerFor(ForLoop *loop, int next) {
        auto l = loop->line;
        int init = State(l), head = State(l), bind = State(l), advance = State(l);
        int body = LowerLoopBody(loop->body, advance, next);
        auto range = Is<RangeExpr>(loop->iter);
        bool numeric = loop->iterkind == IK_RANGE || loop->iterkind == IK_COUNT;
        auto t = numeric ? loop->iter->exprtype : ast.inttypes[IS_I64];
        auto counter = Scratch(t, l);
        auto at = [&] { return FieldAt(l, counter); };
        states[init]->stmts.push_back(Write(l, at(), range ? Copy(range->lo) : Int(l, 0)));
        Node *limit, *element;
        if (numeric) {
            auto bound = Scratch(t, l);
            states[init]->stmts.push_back(Write(l, FieldAt(l, bound), Copy(range ? range->hi : loop->iter)));
            limit = FieldAt(l, bound);
            element = tc.TypeEq(t, loop->vdef->type) ? at() : ast.New<AsCast>(l, at(), loop->vdef->type, false);
        } else {
            auto seqtype = loop->iter->exprtype;
            if (!IsArrayKind(seqtype, A_FIXED))
                tc.Error(loop, "sequence iteration across yield requires a fixed-size array");
            // A named sequence is reread on every iteration. Materialize a
            // temporary once, before the first iteration.
            Node *seq;
            if (Is<Ident>(loop->iter)) seq = Copy(loop->iter);
            else {
                if (Is<Dot>(loop->iter) || Is<Index>(loop->iter))
                    tc.Error(loop, "bind this sequence to a name before iterating across yield");
                auto saved = Scratch(seqtype, l);
                states[init]->stmts.push_back(Write(l, FieldAt(l, saved), Copy(loop->iter)));
                seq = FieldAt(l, saved);
            }
            limit = ast.New<Dot>(l, seq->Clone(ast), "len");
            element = ast.New<Index>(l, seq, at());
        }
        if (loop->idxdef) {
            auto idx = [&] { return FieldAt(l, fields.at(loop->idxdef)); };
            states[init]->stmts.push_back(Write(l, idx(), Int(l, 0)));
            states[advance]->stmts.push_back(ast.New<IncDec>(l, T_INC, idx()));
        }
        states[init]->stmts.push_back(Transition(l, head));
        states[head]->stmts.push_back(Branch(l, ast.New<Binary>(l, T_LT, at(), limit), bind, next));
        states[bind]->stmts.push_back(Write(l, FieldAt(l, fields.at(loop->vdef)), element));
        states[bind]->stmts.push_back(Transition(l, body));
        states[advance]->stmts.push_back(ast.New<IncDec>(l, T_INC, at()));
        states[advance]->stmts.push_back(Transition(l, head));
        return init;
    }

    int LowerMatch(MatchExpr *m, int next, int onbreak, int oncontinue, string_view result = {}) {
        auto wait = Is<Yield>(m->scrutinee);
        if (AwaitsChild(wait) && HasAwait(wait->value))
            return PrepareValue(wait->value, [&] { return LowerMatch(m, next, onbreak, oncontinue, result); });
        if (!AwaitsChild(wait) && HasAwait(m->scrutinee))
            return PrepareValue(m->scrutinee, [&] { return LowerMatch(m, next, onbreak, oncontinue, result); });
        int k = State(m->line);
        auto awaiting = Is<Yield>(m->scrutinee);
        int entry = k;
        Node *scrutinee;
        if (AwaitsChild(awaiting)) {
            auto slot = MatchScratch(awaiting->exprtype, m->line);
            entry = AwaitChild(awaiting, FieldAt(m->line, slot), k);
            scrutinee = FieldAt(m->line, slot);
            if (IsOwnedResult(awaiting->exprtype)) scrutinee = ast.New<Take>(m->line, scrutinee);
        } else scrutinee = Copy(m->scrutinee);
        auto dispatch = ast.New<MatchExpr>(m->line, scrutinee);
        for (auto &arm : m->arms) {
            auto original = arm;
            original.body = nullptr;
            auto a = CloneArm(ast, original);
            auto b = ast.New<Block>(arm.body->line);
            if (arm.binder && !fields.count(arm.binder)) {
                auto body = Copy(arm.body);
                b->stmts.push_back(result.empty() ? body : Write(b->line, FieldAt(b->line, result), body));
            } else {
                int entry = result.empty() ? Lower(arm.body, next, onbreak, oncontinue) : StoreValue(arm.body, result, next);
                if (arm.binder) {
                    if (arm.pat.byref) tc.Error(arm.body, "a borrowed match payload cannot cross yield");
                    Node *value = Id(b->line, a.pat.binder);
                    if (IsResource(arm.binder->type)) value = ast.New<Take>(b->line, value);
                    b->stmts.push_back(Write(b->line, FieldAt(b->line, fields.at(arm.binder)), value));
                }
                b->stmts.push_back(Transition(b->line, entry));
            }
            a.body = b;
            dispatch->arms.push_back(std::move(a));
        }
        states[k]->stmts.push_back(Transition(m->line, next));
        states[k]->stmts.push_back(dispatch);
        return entry;
    }

    int FailTask(Line l, Node *code) {
        auto wait = tc.Subst(source->sf->yieldtype);
        auto tag = wait->kind == TY_ENUM ? wait->enu->en->FindVariant("Failure") : nullptr;
        if (!tag) tc.Error(l, "task::fail requires the standard task::Wait.Failure variant");
        auto failure = ast.New<StructLit>(l, ast.VariantTypeOf(wait, tag, l));
        failure->inits.push_back({"code", code});
        return Deliver(l, 0, failure, CoroutineDone);
    }
    Node *AfterAdmission(Line l, int next) {
        // A rejected spawn has disposed its cold arguments. Leave before the
        // next operand or statement can run.
        auto failed = ast.New<Call>(l, Id(l, "task::failure_pending"));
        auto code = ast.New<Call>(l, Id(l, "task::failure_code"));
        failed->scopeop = code->scopeop = true;
        return Branch(l, failed, FailTask(l, code), next);
    }
    int Lower(Node *n, int next, int onbreak, int oncontinue) {
        auto l = n->line;
        if (auto c = Is<Call>(n); c && c->spec && tc.TaskFailure(c->spec->sf)) {
            auto observed = ast.New<Call>(l, Id(l, "task::observe_error"));
            observed->scopeop = true;
            return PrepareValue(c->args.front(), [&] {
                observed->args.push_back(Copy(c->args.front()));
                return FailTask(l, observed);
            });
        }
        if (IsSynchRegion(n)) {
            int k = State(l);
            states[k]->stmts.push_back(Copy(n));
            states[k]->stmts.push_back(Transition(l, next));
            return k;
        }
        if (auto loop = Is<ForLoop>(n)) return PrepareValue(loop->iter, [&] { return LowerFor(loop, next); });
        if (auto m = Is<MatchExpr>(n)) return LowerMatch(m, next, onbreak, oncontinue);
        if (auto b = Is<Block>(n)) return LowerBlock(b, next, onbreak, oncontinue);
        if (auto r = Is<Return>(n)) {
            if (!r->from.empty()) tc.Error(r, "return from cannot cross a coroutine boundary");
            return Finish(l, r->vals.empty() ? nullptr : r->vals.front());
        }
        if (auto y = Is<Yield>(n)) {
            if (!y->awaits && AwaitsChild(Is<Yield>(y->value)))
                return PrepareValue(Is<Yield>(y->value)->value, [&] { return Suspend(y, next); });
            return PrepareValue(y->value, [&] { return Suspend(y, next); });
        }
        if (auto w = Is<While>(n)) {
            int k = State(l);
            int body = LowerLoopBody(w->body, k, next);
            auto test = TestValue(w->cond, body, next);
            states[k]->stmts.push_back(Transition(l, test));
            return k;
        }
        if (auto loop = Is<LoopExpr>(n)) return LowerLoop(loop, next);
        if (auto early = Is<EarlyBlock>(n)) return LowerEarly(early, next, oncontinue);
        if (auto branch = Is<IfExpr>(n)) {
            int a = LowerBlock(branch->thenb, next, onbreak, oncontinue);
            int b = branch->elseb ? Lower(branch->elseb, next, onbreak, oncontinue) : next;
            return TestValue(branch->cond, a, b);
        }
        if (auto br = Is<Break>(n)) {
            if (onbreak < 0) tc.Error(br, "expected an enclosing loop or block for this break");
            int exit = Leave(l, breakbase, onbreak);
            if (!br->val) return exit;
            return breakfield.empty() ? Lower(br->val, exit, onbreak, oncontinue) : StoreValue(br->val, breakfield, exit);
        }
        if (Is<Continue>(n)) {
            if (oncontinue < 0) tc.Error(n, "expected a coroutine loop for this continue");
            return Leave(l, loopbase, oncontinue);
        }
        auto vd = Is<VarDecl>(n);
        if (vd && vd->byref) tc.Error(n, "a borrowed coroutine binding cannot cross a suspension");
        if (vd && vd->defs.size() > 1 && vd->inits.size() != 1) {
            // Separate initializers bind from left to right. A later one
            // may use an earlier binding or suspend before producing its value.
            for (size_t i = vd->inits.size(); i-- > 0;) {
                auto field = fields.at(vd->defs[i]);
                auto rhs = PackCold(l, vd->defs[i], vd->inits[i]);
                if (HasAwait(rhs)) next = StoreValue(rhs, field, next);
                else next = Lower(Write(l, FieldAt(l, field), rhs), next, onbreak, oncontinue);
            }
            return next;
        }
        // Direct awaits retain the ownership-aware destination path below.
        auto assign = Is<Assign>(n);
        Node *init = vd && vd->inits.size() == 1 ? vd->inits.front() : assign ? assign->rhs : nullptr;
        if (assign && HasAwait(assign->rhs)) return AwaitAssignment(assign, next);
        if (auto wait = Is<Yield>(init); AwaitsChild(wait)) {
            if (HasAwait(wait->value))
                return PrepareValue(wait->value, [&] { return Lower(n, next, onbreak, oncontinue); });
        } else if (HasAwait(n)) {
            auto use = [&] { return Lower(n, next, onbreak, oncontinue); };
            return vd || assign ? EagerOperands(n, use) : PrepareValue(n, use);
        }
        int k = State(l);
        auto b = states[k];
        Node *target = nullptr, *rhs = nullptr;
        bool admission = ContainsTransfer(n, true);
        if (admission) MarkTaskSite(b, l);
        if (vd && vd->defs.size() > 1) {
            // Receive all results of one call before moving them to their
            // frame slots. The ordinary declaration preserves its return ABI.
            auto values = Is<VarDecl>(Copy(vd));
            auto receive = ast.New<Block>(l);
            receive->stmts.push_back(values);
            for (size_t i = 0; i < vd->defs.size(); ++i) {
                auto field = fields.at(vd->defs[i]);
                values->names[i] = ast.Intern(cat("#result", i));
                Node *value = Id(l, values->names[i]);
                if (IsResource(vd->defs[i]->type)) value = ast.New<Take>(l, value);
                receive->stmts.push_back(Write(l, FieldAt(l, field), PackCold(l, vd->defs[i], value)));
            }
            b->stmts.push_back(receive);
        } else if (vd) {
            target = FieldAt(l, fields.at(vd->defs[0]));
            if (!vd->inits.empty()) rhs = PackCold(l, vd->defs[0], vd->inits.front());
        } else if (auto a = Is<Assign>(n); a && a->op == T_ASSIGN) {
            target = Copy(a->lval);
            auto id = Is<Ident>(a->lval);
            rhs = PackCold(l, id ? id->vdef : nullptr, a->rhs);
        } else if (Is<Defer>(n)) {
            tc.Error(n, "this control construct has no coroutine lowering yet");
        } else {
            b->stmts.push_back(Copy(n));
        }
        auto y = Is<Yield>(rhs);
        if (AwaitsChild(y)) return AwaitChild(y, target, next);
        if (y && !input) tc.Error(y, "a yield used as a value requires a receives type");
        if (rhs) b->stmts.push_back(Write(l, target, y ? Id(l, "#input") : Copy(rhs)));
        if (!y && admission) {
            b->stmts.push_back(AfterAdmission(l, next));
            return k;
        }
        b->stmts.push_back(Transition(l, next));
        return y ? Suspend(y, k) : k;
    }

    SFunction *Function(string_view ns, string_view name, TypeExpr *result) {
        auto sf = new SFunction();
        ast.functions.push_back(sf);
        sf->ns = ns;
        sf->name = name;
        sf->qname = ast.QualifiedName(ns, name);
        sf->line = sf->end = line;
        sf->has_rets = true;
        if (result) sf->rets.push_back(result);
        sf->body = ast.New<Block>(line);
        return sf;
    }

    int Target(Node *n) {
        auto a = Is<Assign>(n);
        auto id = a ? Is<Ident>(a->lval) : nullptr;
        auto target = a ? Is<IntLit>(a->rhs) : nullptr;
        return id && id->name == "#state" && target ? int(target->val) : -1;
    }

    void EachTransition(Node *n, const function<void(int)> &visit) {
        if (!n) return;
        auto target = Target(n);
        if (target >= 0) visit(target);
        else n->Children([&](Node *child) { EachTransition(child, visit); });
    }

    // A straight-line stretch is one dispatch arm regardless of how many
    // source statements it contains. Resume entries retain their own label.
    void MergeStates(int entry) {
        vector<int> incoming(states.size());
        ++incoming[entry];
        for (int k : continuations) ++incoming[k];
        for (auto b : states) EachTransition(b, [&](int k) { ++incoming[k]; });
        for (int i = 1; i < (int)states.size(); ++i) {
            auto b = states[i];
            if (!b) continue;
            while (!b->stmts.empty()) {
                int next = Target(b->stmts.back());
                if (next <= 0 || next == i || incoming[next] != 1 || !states[next]) break;
                b->stmts.pop_back();
                auto &more = states[next]->stmts;
                b->stmts.insert(b->stmts.end(), more.begin(), more.end());
                states[next] = nullptr;
            }
        }
    }

    SFunction *DeclareDriver(string_view name, bool first) {
        auto fn = Function(source->sf->isasync ? "task" : "coro", name, step);
        fn->corodriver = source;
        fn->isrec = true;
        fn->params.push_back({ "#frame", line, layout->driverref ? layout->driverref : ast.RefTo(frame, line) });
        if (input && !first) fn->params.push_back({ "#input", line, input });
        ast.NS(fn->ns).functionmap[name].push_back(fn);
        return fn;
    }

    void Driver(SFunction *fn, int entry, bool first) {
        auto pc = [&] { return FieldAt(line, CoroutinePC); };
        auto bad = first ? T_NEQ : input ? T_LTEQ : T_LT;
        auto invalid = ast.New<Binary>(line, bad, pc(), Int(line, 0));
        auto trap = ast.New<Block>(line);
        Line at { 0, -1 };
        auto msg = first ? "coroutine start requires a fresh frame" :
                   input ? "coroutine resume requires a suspended frame" :
                           "cannot resume a running or completed coroutine";
        trap->stmts.push_back(CallName(at, "::abort", { ast.New<StrLit>(line, msg) }));
        fn->body->stmts.push_back(ast.New<IfExpr>(line, invalid, trap, nullptr));
        auto state = ast.New<VarDecl>(line, true);
        state->names.push_back("#state");
        state->inits.push_back(pc());
        fn->body->stmts.push_back(state);
        fn->body->stmts.push_back(Write(line, pc(), Int(line, CoroutineRunning)));
        auto loopbody = ast.New<Block>(line);
        auto dispatch = ast.New<MatchExpr>(line, Id(line, "#state"));
        auto arm = [&](int i, Block *b) {
            auto &a = dispatch->arms.emplace_back();
            a.pat.kind = P_LIST;
            a.pat.items.push_back({ Int(line, i) });
            a.body = b;
        };
        auto start = ast.New<Block>(line);
        start->stmts.push_back(Transition(line, entry));
        set<int> reachable;
        if (!input || first) {
            arm(0, start);
            reachable.insert(entry);
        }
        if (!first) reachable.insert(continuations.begin(), continuations.end());
        vector<int> pending(reachable.begin(), reachable.end());
        while (!pending.empty()) {
            int k = pending.back();
            pending.pop_back();
            EachTransition(states[k], [&](int target) {
                if (reachable.insert(target).second) pending.push_back(target);
            });
        }
        for (int k : reachable) arm(k, states[k]);
        auto &other = dispatch->arms.emplace_back();
        other.body = CallName(line, "::assert", { ast.New<BoolLit>(line, false) });
        loopbody->stmts.push_back(dispatch);
        fn->body->stmts.push_back(ast.New<LoopExpr>(line, loopbody));
    }

    void CloseDriver() {
        auto dispatch = ast.New<MatchExpr>(line, FieldAt(line, CoroutinePC));
        auto arm = [&](int tag) {
            auto body = ast.New<Block>(line);
            auto &a = dispatch->arms.emplace_back();
            a.pat.kind = P_LIST;
            a.pat.items.push_back({ Int(line, tag) });
            a.body = body;
            return body;
        };
        auto cold = arm(0);
        cold->stmts.push_back(Write(line, FieldAt(line, CoroutinePC), Int(line, CoroutineRunning)));
        for (auto p : source->params) {
            if (!IsOwnedHandle(p->type)) continue;
            auto close = ast.New<Call>(p->line, Id(p->line, IsChannelEnd(p->type) ? "channel::close" : IsNetHandle(p->type) ? "net::close" : "file::close"));
            close->resourcecleanup = true;
            close->args.push_back(ast.New<Take>(p->line, FieldAt(p->line, fields.at(p))));
            auto cleanup = ast.New<Block>(p->line);
            cleanup->stmts.push_back(close);
            // Normal defer resolution checks the nominal close operation and
            // unwinds the transferred parameters in reverse argument order.
            cold->stmts.push_back(ast.New<Defer>(p->line, cleanup));
        }
        arm(CoroutineDone);
        for (auto &[tag, pending] : suspendedcleanups) {
            auto body = arm(tag);
            body->stmts.push_back(Write(line, FieldAt(line, CoroutinePC), Int(line, CoroutineRunning)));
            RegisterCleanups(body, pending, 0);
        }
        auto &invalid = dispatch->arms.emplace_back();
        invalid.body = CallName({0, -1}, "::abort", {ast.New<StrLit>(line, "cannot close a running coroutine")});
        plan.close->body->stmts.push_back(dispatch);
        plan.close->body->stmts.push_back(Write(line, FieldAt(line, CoroutinePC), Int(line, CoroutineDone)));
    }

    void Build() {
        TypeCheck::Saved<decltype(tc.extrabindings)> bindings(tc.extrabindings, &source->bindings);
        auto result = Result(source->rets);
        if (plan.recursiveprotocol && !tc.TypeEq(step, result))
            tc.Error(line, "a recursively driven coroutine needs an explicit completion type");
        step = plan.step = result;
        plan.resume->rets[0] = step;
        if (plan.start) plan.start->rets[0] = step;
        for (size_t i = 0; i < source->params.size(); ++i)
            fields.emplace(source->params[i], layout->fields[1 + i].name);
        for (auto n : source->body->stmts) Collect(n);
        Collect(source->body->tail);
        Ast::CoroutineClone clone { operands, fields, coldslots, [&](TypeExpr *t) {
            tc.WithBindings(source->bindings, [&] { t = tc.Subst(t); });
            return t;
        } };
        TypeCheck::Saved<decltype(ast.coroclone)> mapping(ast.coroclone, &clone);
        // State zero denotes a fresh frame independently of source layout.
        states.push_back(nullptr);
        auto end = source->rets.empty() ? Finish(line, nullptr) : State(line);
        if (!source->rets.empty())
            states[end]->stmts.push_back(CallName(line, "::assert", { ast.New<BoolLit>(line, false) }));
        int entry = LowerBlock(source->body, end, -1, -1, true);
        MergeStates(entry);
        Driver(plan.resume, entry, false);
        if (input) Driver(plan.start, entry, true);
        if (plan.close) CloseDriver();
    }
};

inline void TypeCheck::DeclareCoroutine(FnSpec *spec, vector<Val> &args, Node *site) {
    auto &plan = coroutines[spec];
    plan.site = site;
    plan.args = args;
    try {
        CoroutineLowering(*this, spec, plan).Declare();
    } catch (...) {
        spec->failed = true;
        throw;
    }
    coroutineorder.push_back(spec);
}

inline void TypeCheck::FinishCoroutine(FnSpec *spec) {
    auto &plan = coroutines.at(spec);
    if (spec->failed) throw Abandoned {};
    if (plan.ready) return;
    if (plan.checking) {
        plan.recursiveprotocol = true;
        return;
    }
    FlagScope active(plan.checking, true);
    try {
        FlagScope witness(corowitness, true);
        CheckSpecBody(spec, &plan.args, plan.site->line, Is<Call>(plan.site));
        CoroutineLowering(*this, spec, plan).Build();
        plan.ready = true;
    } catch (...) {
        spec->failed = true;
        throw;
    }
}

inline void TypeCheck::FinishPendingCoroutines() {
    while (checkedcoroutines < coroutineorder.size()) {
        auto spec = coroutineorder[checkedcoroutines++];
        CheckRoot([&] { FinishCoroutine(spec); });
    }
}

} // namespace goose
