// Clean-room partial OpenSCAD CLI control written from scratch using only the C++17 standard library.
#include <fstream>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>

namespace {

void print_version() {
    std::cerr << "OpenSCAD version 2026.11-RC1\n";
}

void print_help() {
    std::cerr << "Usage: openscad [options] file.scad\n"
              << "  -v, --version   Show version\n"
              << "  -h, --help      Show help\n"
              << "  -o <file>       Output file\n";
}

std::string trim(const std::string& s) {
    const auto first = s.find_first_not_of(" \t\r\n");
    if (first == std::string::npos) return "";
    const auto last = s.find_last_not_of(" \t\r\n");
    return s.substr(first, last - first + 1);
}

std::vector<std::string> evaluate_echos(const std::string& source) {
    std::vector<std::string> lines;
    std::istringstream in(source);
    std::string raw;
    while (std::getline(in, raw)) {
        const std::string line = trim(raw);
        if (line.rfind("echo(", 0) == 0) {
            const auto close = line.rfind(");");
            if (close != std::string::npos && close >= 5) {
                lines.push_back("ECHO: " + trim(line.substr(5, close - 5)));
            }
        }
    }
    return lines;
}

}  // namespace

int main(int argc, char* argv[]) {
    std::string input_path;
    std::string output_path;
    for (int i = 1; i < argc; ++i) {
        const std::string arg = argv[i];
        if (arg == "-v" || arg == "--version") {
            print_version();
            return 0;
        }
        if (arg == "-h" || arg == "--help") {
            print_help();
            return 0;
        }
        if (arg == "-o" && i + 1 < argc) {
            output_path = argv[++i];
            continue;
        }
        if (!arg.empty() && arg[0] != '-') {
            input_path = arg;
        }
    }
    if (input_path.empty()) {
        std::cerr << "ERROR: No input file specified.\n";
        return 1;
    }
    std::string source;
    if (input_path == "-") {
        std::ostringstream buf;
        buf << std::cin.rdbuf();
        source = buf.str();
    } else {
        std::ifstream fin(input_path);
        if (!fin) {
            std::cerr << "Can't open input file '" << input_path << "'!\n";
            return 1;
        }
        std::ostringstream buf;
        buf << fin.rdbuf();
        source = buf.str();
    }
    const auto echos = evaluate_echos(source);
    if (!output_path.empty() && output_path != "-") {
        std::ofstream fout(output_path);
        if (!fout) {
            std::cerr << "Can't open output file '" << output_path << "'!\n";
            return 1;
        }
        for (const auto& line : echos) {
            fout << line << "\n";
        }
    } else {
        for (const auto& line : echos) {
            std::cerr << line << "\n";
        }
    }
    return 0;
}
