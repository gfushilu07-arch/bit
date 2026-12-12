// Portable source directory shared by the project driver and the offline reader.
#pragma once

namespace goose {

struct VendorRoot {
    string name, commit, checkout;
};

// The driver verifies the project under its write guard immediately before
// publication. The exporter never edits the inputs or a previous directory.
void ExportVendor(const string &destination, const string &lock, const vector<VendorRoot> &roots,
                  const string &git, const function<void()> &recheck);

}  // namespace goose
