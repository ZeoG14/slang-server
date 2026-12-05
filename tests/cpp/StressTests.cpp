// SPDX-FileCopyrightText: Hudson River Trading
// SPDX-License-Identifier: MIT

#include "utils/ServerHarness.h"
#include <catch2/generators/catch_generators.hpp>
#include <string>

namespace {

/// Text generated for a stress case and the text that starts its most deeply nested token.
struct GeneratedSource {
    std::string text;
    std::string deepestToken;
};

/// Builds `count` copies of a string.
std::string repeat(std::string_view piece, size_t count) {
    std::string result;
    result.reserve(piece.size() * count);
    for (size_t i = 0; i < count; i++)
        result += piece;
    return result;
}

/// An assignment whose right-hand side is nested `depth` parentheses deep.
GeneratedSource nestedExpressions(size_t depth) {
    return {"module stress_expr;\n  logic deepest;\n  assign deepest = " + repeat("(", depth) +
                "deepest" + repeat(")", depth) + ";\nendmodule\n",
            "deepest)"};
}

/// An initial block containing `depth` nested begin/end blocks.
GeneratedSource nestedBlocks(size_t depth) {
    return {"module stress_blocks;\n  logic deepest;\n  initial " + repeat("begin ", depth) +
                "deepest = 1; " + repeat("end ", depth) + "\nendmodule\n",
            "deepest = 1"};
}

/// A module containing `depth` nested if-generate blocks.
GeneratedSource nestedGenerates(size_t depth) {
    return {"module stress_generate;\n" + repeat("if (1) begin\n", depth) + "logic deepest;\n" +
                repeat("end\n", depth) + "endmodule\n",
            "deepest;"};
}

/// A chain of `depth` macros where each one expands to the previous one.
GeneratedSource chainedMacros(size_t depth) {
    std::string text = "`define M0 deepest\n";
    for (size_t i = 1; i <= depth; i++)
        text += fmt::format("`define M{} `M{}\n", i, i - 1);
    text += fmt::format(
        "module stress_macro;\n  logic deepest;\n  assign deepest = `M{};\nendmodule\n", depth);
    return {text, fmt::format("`M{};", depth)};
}

/// A module with `count` ports and an instance connecting all of them by name.
GeneratedSource densePorts(size_t count) {
    std::string ports;
    std::string connections;
    for (size_t i = 0; i < count; i++) {
        ports += fmt::format("{}input logic p{}\n", i ? "," : "", i);
        connections += fmt::format("{}.p{}(p[{}])\n", i ? "," : "", i, i);
    }
    return {"module stress_leaf(\n" + ports + ");\nendmodule\nmodule stress_top;\n  logic [" +
                std::to_string(count - 1) + ":0] p;\n  stress_leaf leaf(\n" + connections +
                ");\nendmodule\n",
            fmt::format("p[{}])", count - 1)};
}

/// Sends every document request the server supports at `position`.
void requestEverything(ServerHarness& server, DocumentHandle& doc, lsp::Position position) {
    lsp::TextDocumentIdentifier id{.uri = doc.doc->getURI()};
    lsp::Range whole{.start = {0, 0}, .end = doc.end().getPosition()};
    server.getDocDocumentSymbol({.textDocument = id});
    server.getDocInlayHint({.textDocument = id, .range = whole});
    server.getDocCodeLens({.textDocument = id});
    server.getDocHover({.textDocument = id, .position = position});
    server.getDocDefinition({.textDocument = id, .position = position});
    server.getDocDocumentHighlight({.textDocument = id, .position = position});
    server.getDocCompletion({.textDocument = id, .position = position});
    doc.getDiagnostics();
}

/// Opens generated source, requests every feature at its deepest point, then checks the server
/// still answers a request on an ordinary file.
void checkSurvives(const GeneratedSource& source) {
    ServerHarness server;
    auto doc = server.openFile("stress.sv", source.text);
    requestEverything(server, doc, doc.before(source.deepestToken).getPosition());

    auto control = server.openFile("control.sv", "module control; logic ok; endmodule\n");
    CHECK(control.getSymbolTree().size() == 1);
}

} // namespace

TEST_CASE("Deeply nested expressions", "[.stress]") {
    checkSurvives(nestedExpressions(GENERATE(size_t{256}, size_t{1023}, size_t{4096})));
}

TEST_CASE("Deeply nested begin blocks", "[.stress]") {
    checkSurvives(nestedBlocks(GENERATE(size_t{256}, size_t{1023}, size_t{4096})));
}

TEST_CASE("Deeply nested generate blocks", "[.stress]") {
    checkSurvives(nestedGenerates(GENERATE(size_t{64}, size_t{256}, size_t{1024})));
}

TEST_CASE("Long macro expansion chains", "[.stress]") {
    checkSurvives(chainedMacros(GENERATE(size_t{256}, size_t{1024})));
}

/// Crashes on a 1 MiB stack; see tests/system/repro/macro-chain-stack/README.md.
TEST_CASE("Macro expansion chains past the 1 MiB stack budget", "[.known-crash]") {
    checkSurvives(chainedMacros(4096));
}

TEST_CASE("Dense port lists", "[.stress]") {
    checkSurvives(densePorts(GENERATE(size_t{512}, size_t{4096})));
}

TEST_CASE("Watched-file notifications with long URIs", "[.stress]") {
    ServerHarness server;
    auto length = GENERATE(size_t{1024}, size_t{16384});
    auto path = fs::temp_directory_path() / repeat("d/", length / 2) / "stress.sv";
    server.onWorkspaceDidChangeWatchedFiles(
        {.changes = {{.uri = URI::fromFile(path), .type = lsp::FileChangeType::Created}}});

    auto control = server.openFile("control.sv", "module control; logic ok; endmodule\n");
    CHECK(control.getSymbolTree().size() == 1);
}
