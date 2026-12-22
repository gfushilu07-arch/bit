// Portable source directory shared by the project driver and the offline reader.
#pragma once

namespace goose {

// Platform SHA-256 over exact bytes, shared with the debug artifact manifest.
string ContentDigest(string_view bytes);

struct VendorRoot {
    string name, commit, url, checkout;
};

// The project manifest, not the invoking process's working directory, owns
// relative vendor paths. An empty option leaves ordinary resolution alone.
string VendorDirectory(const string &manifest, const string &option);

inline bool TakeVendorOption(const string &arg, string &option) {
    constexpr string_view prefix = "--vendored=";
    if (!option.empty()) return false;
    if (arg == "--vendored") option = "vendor";
    else if (arg.starts_with(prefix) && arg.size() > prefix.size()) option = arg.substr(prefix.size());
    else return false;
    return true;
}

// Keep IDs rather than whole packages in memory. Parsing reads the checked
// bytes even when an editor has an unsaved buffer for an exported source.
struct VendorSources {
    string directory;
    map<string, string> slots;  // Package name -> source directory under src/.
    map<string, string> ids;

    void Verify(const string &lock, const vector<VendorRoot> &roots);
    string Load(const string &path) const;
};

// The driver verifies the project under its write guard immediately before
// publication. The exporter never edits the inputs or a previous directory.
void ExportVendor(const string &destination, const string &lock, const vector<VendorRoot> &roots,
                  const string &git, const function<void()> &recheck);

}  // namespace goose
