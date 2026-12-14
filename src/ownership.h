// Validate resource use sites after overload selection and argument adjustment.
// The ordinary flow checker owns moves, reservations, joins and scope exits.
#pragma once

namespace goose {

inline void TypeCheck::CheckResourceUses() {
    enum Use { Ordinary, Consume, EndpointPair, Borrow, Destination, GroupReceiver, JoinBinding, JoinOperand, StreamOperand, AwaitOperand };
    vector<VarDef *> borrowed;
    unordered_set<VarDef *> groups;
    const Node *pending = nullptr;
    function<void(Node *, Use)> visit = [&](Node *n, Use use) {
        if (!n || Is<FunVal>(n) || Is<FnDecl>(n)) return;
        if (pending && (Is<Return>(n) || Is<Break>(n) || Is<Continue>(n)))
            Error(n, "evaluate the control-flow argument before transferring the resource",
                  {{LocOf(pending), "ownership would be in transit here"}});
        auto t = n->exprtype;
        bool application = !ast.IsTaskModule(n->line.fileidx) && !ast.IsStreamModule(n->line.fileidx) &&
                           !ast.IsChannelModule(n->line.fileidx);
        if (application && IsGroup(t) && use != GroupReceiver) {
            auto opening = Is<Call>(n);
            if (!opening || !opening->scopeop) Error(n, "a task group can only be used as its operation's receiver");
        }
        if (application && IsGroup(t) && use == GroupReceiver) {
            auto id = Is<Ident>(n);
            if (!id || !groups.count(id->vdef))
                Error(n, "this operation requires its enclosing async scope binding");
        }
        if (auto take = Is<Take>(n)) {
            if (IsStream(t) && application && use != StreamOperand)
                Error(n, "a stream handle can only be consumed by await stream::close");
            if (IsJoin(t) && application && use != JoinOperand)
                Error(n, "a join handle can only be consumed by await task::join");
            if (use != Consume && use != JoinOperand && use != StreamOperand && use != AwaitOperand)
                Error(n, "a resource move needs a consuming destination");
            if (find(borrowed.begin(), borrowed.end(), take->source) != borrowed.end())
                Error(n, IsOwnedFrame(t) ? "cannot move a frame while the same call drives it"
                                         : IsNetHandle(t) ? "cannot move a network handle while the same call borrows it"
                                         : IsChannelEnd(t) ? "cannot move a channel endpoint while the same call borrows it"
                                         : IsFileWriter(t) ? "cannot move a writer while the same call borrows it"
                                         : "cannot move a reader while the same call borrows it");
            return;
        }
        if (auto id = Is<Ident>(n); id && id->vdef && IsResource(id->vdef->type)) {
            if (use != Borrow && use != Destination)
                Error(id, cat("use take ", id->name, " to transfer ownership"));
            return;
        }
        if (IsResource(t) && use != Consume && use != EndpointPair && use != Destination && use != AwaitOperand &&
            !(IsGroupHandle(t) && (use == JoinBinding || use == JoinOperand || use == StreamOperand || use == Ordinary)))
            Error(n, "an owned result must be consumed");
        if (auto y = Is<Yield>(n); y && y->awaits) {
            visit(y->value, IsOwnedFrame(y->value->exprtype) ? AwaitOperand : Ordinary);
            return;
        }
        if (auto lit = Is<StructLit>(n); lit && IsHandleBundle(t)) {
            for (size_t i = 0; i < lit->inits.size(); ++i)
                visit(lit->inits[i].val, IsOwnedHandle(lit->sinst->ftypes[lit->fieldindices[i]]) ? Consume : Ordinary);
            return;
        }
        if (auto c = Is<Call>(n)) {
            auto sf = c->spec ? c->spec->sf : nullptr;
            if (application && ChannelFunction(sf, "bounded") && use != EndpointPair)
                Error(c, "bind both channel endpoints at the same declaration");
            bool taskapi = sf && ast.IsTaskModule(sf->line.fileidx);
            bool streamapi = sf && ast.IsStreamModule(sf->line.fileidx);
            if (application && streamapi && (sf->name == "next" || sf->name == "close") && use != AwaitOperand)
                Error(n, "stream::next and stream::close must be awaited by the consumer");
            if (application && IsStream(t) && (!taskapi || sf->name != "stream" || (use != JoinBinding && use != Ordinary)))
                Error(n, "a stream handle cannot escape its task group");
            if (application && taskapi && sf->name == "join" && use != AwaitOperand)
                Error(n, "task::join must be awaited within its task group");
            if (application && IsJoin(t) && (!taskapi || sf->name != "spawn" ||
                (use != JoinBinding && use != JoinOperand && use != Ordinary)))
                Error(n, "a join handle cannot escape its task group");
            if (pending && c->spec && (!c->spec->needs.empty() || TaskFailure(sf) || TaskAdmission(sf)))
                Error(c, "evaluate this possibly nonlocal call before transferring the resource",
                      {{LocOf(pending), "ownership would be in transit here"}});
            if (IsResource(t) && (!c->spec || c->builtin >= 0))
                Error(c, "this operation cannot produce an owned resource");
            auto an = c->ArgNodes();
            const bool drive = c->spec && c->spec->sf->corodriver && !ResourceClose(c->spec->sf) &&
                               IsOwnedFrame(c->spec->argtypes.front()->ref->sub);
            if (application && (IOFunction(sf, "open_reader") || IOFunction(sf, "create_new")) && use != AwaitOperand)
                Error(n, cat(sf->qname, " must be awaited to receive its owned result"));
            bool netborrow = NetFunction(sf, "accept") || NetFunction(sf, "read_some") ||
                             NetFunction(sf, "read_exact") || NetFunction(sf, "write_all") ||
                             NetFunction(sf, "write_some") || NetFunction(sf, "shutdown_write");
            if (application && (netborrow || NetFunction(sf, "listen") || NetFunction(sf, "connect")) && use != AwaitOperand)
                Error(n, "a network operation must be awaited by its owner");
            const bool read_at = IOFunction(sf, "read_at");
            if (application && read_at && use != AwaitOperand)
                Error(n, "io::read_at must be awaited by the reader owner");
            const bool write_at = IOFunction(sf, "write_at");
            if (application && write_at && use != AwaitOperand)
                Error(n, "io::write_at must be awaited by the writer owner");
            const bool read = read_at || FileFunction(sf, "read_into") || FileFunction(sf, "read_into_checked");
            const bool observe = taskapi && (sf->name == "request_cancel" || sf->name == "finished");
            const bool channelio = ChannelFunction(sf, "send") || ChannelFunction(sf, "recv");
            if (application && channelio && use != AwaitOperand)
                Error(n, "channel::send and channel::recv must be awaited by the endpoint owner");
            const bool endpoint = channelio || ChannelFunction(sf, "clone") || ChannelFunction(sf, "readable");
            const bool streamread = streamapi && sf->name == "next";
            const bool borrows_first = netborrow || NetFunction(sf, "local_addr") || read || write_at || drive || observe || endpoint || streamread;
            auto outerpending = pending;
            Saved<const Node *> arguments(pending, outerpending);
            for (size_t i = 0; i < an.size(); ++i) {
                auto pt = c->spec && i < c->spec->argtypes.size() ? c->spec->argtypes[i] : nullptr;
                auto arg = an[i];
                if (i == 0 && borrows_first) {
                    if (auto ref = Is<Unary>(arg); ref && ref->synth) arg = ref->child;
                    auto id = Is<Ident>(arg);
                    if (!id) {
                        if (netborrow || NetFunction(sf, "local_addr")) Error(arg, "a network operation requires a named handle");
                        if (write_at) Error(arg, "a file write requires a short borrow of its binding");
                        if (endpoint) Error(arg, "a channel operation requires a named endpoint");
                        if (streamread) Error(arg, "stream::next requires a named stream handle");
                        if (observe) Error(arg, sf->name == "finished" ? "task observation requires a named join handle"
                                                                      : "task cancellation requires a named join handle");
                        Error(arg, drive ? "an owning frame must be driven through its binding"
                                         : "a file read requires a short borrow of its binding");
                    }
                    visit(arg, Borrow);
                    borrowed.push_back(id->vdef);
                } else if (i == 0 && taskapi && (c->scopeop || TaskSpawn(sf) || sf->name == "below" || sf->name == "cancel"))
                    visit(arg, GroupReceiver);
                else if (i == 0 && streamapi && sf->name == "close") visit(arg, StreamOperand);
                else if (i == 0 && taskapi && sf->name == "join") visit(arg, JoinOperand);
                else visit(arg, IsResource(pt) ? Consume : Ordinary);
                if (IsResource(pt)) pending = arg;
            }
            pending = outerpending;   // The call now owns its evaluated arguments.
            if (c->fvbody) visit(c->fvbody, use);
            if (c->defaultinit) visit(c->defaultinit, use);
            if (borrows_first) borrowed.pop_back();
            return;
        }
        if (auto vd = Is<VarDecl>(n)) {
            if (vd->unpackhandles) {
                visit(vd->inits.front(), Consume);
                return;
            }
            if (vd->defs.size() == 2 && vd->inits.size() == 1) {
                auto pair = Is<Call>(vd->inits.front());
                if (pair && pair->spec && ChannelFunction(pair->spec->sf, "bounded")) {
                    visit(pair, EndpointPair);
                    return;
                }
            }
            if (vd->defs.size() == 1 && vd->inits.size() == 1 && IsGroup(vd->defs[0]->type)) {
                auto open = Is<Call>(vd->inits.front());
                if (open && open->scopeop) groups.insert(vd->defs[0]);
            }
            for (size_t i = 0; i < vd->inits.size(); ++i)
                visit(vd->inits[i], i < vd->defs.size() && IsGroupHandle(vd->defs[i]->type) ? JoinBinding :
                      i < vd->defs.size() && IsResource(vd->defs[i]->type) ? Consume : Ordinary);
            return;
        }
        if (auto a = Is<Assign>(n)) {
            visit(a->lval, Destination);
            visit(a->rhs, IsResource(a->lval->exprtype) ? Consume : Ordinary);
            return;
        }
        if (auto r = Is<Return>(n)) {
            for (auto v : r->vals) visit(v, Consume);
            return;
        }
        if (auto b = Is<Block>(n)) {
            for (auto s : b->stmts) visit(s, Ordinary);
            visit(b->tail, use);
            return;
        }
        if (auto branch = Is<IfExpr>(n)) {
            visit(branch->cond, Ordinary);
            visit(branch->thenb, use);
            visit(branch->elseb, use);
            return;
        }
        if (auto m = Is<MatchExpr>(n)) {
            visit(m->scrutinee, IsOwnedResult(m->scrutinee->exprtype) ? Consume : Ordinary);
            for (auto &arm : m->arms) visit(arm.body, use);
            return;
        }
        if (IsResource(t))
            Error(n, "a resource must come from its constructor or an explicit transfer");
        n->Children([&](Node *child) { visit(child, Ordinary); });
    };
    for (auto g : ast.globals) {
        if (g->defs.empty() || failedglobals.count(g->defs.front())) continue;
        borrowed.clear();
        CheckItem([&] { visit(g, Ordinary); });
    }
    for (auto sp : ast.fnspecs) {
        if (sp->failed || !sp->body || FileFunction(sp->sf) || IOFunction(sp->sf) || NetFunction(sp->sf) || ChannelFunction(sp->sf) || ast.IsTaskModule(sp->sf->line.fileidx) ||
            ast.IsStreamModule(sp->sf->line.fileidx) || sp->sf->isextern ||
            sp->sf->corosource || sp->sf->corodriver) continue;
        borrowed.clear();
        groups.clear();
        CheckItem([&] {
            if (sp->rets.size() > 1 && any_of(sp->rets.begin(), sp->rets.end(), IsResource))
                Error(sp->sf->line, "a resource must be the only function result");
            if (sp->sf->isthread && any_of(sp->argtypes.begin(), sp->argtypes.end(), IsResource))
                Error(sp->sf->line, "a resource cannot cross a thread boundary");
            visit(sp->body, sp->rets.size() == 1 && IsResource(sp->rets[0]) ? Consume : Ordinary);
        });
    }
}
} // namespace goose
