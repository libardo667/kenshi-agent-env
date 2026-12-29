#pragma once

namespace KenshiAgentTelemetry
{
    // Notices when the native command request file has been replaced.
    //
    // A file left by an earlier session must not be replayed, and a real
    // request must never be mistaken for one. Only the clock separates them:
    // whatever is there before this session has announced itself is old, and
    // anything written later was meant for it. So `Arm` runs before the first
    // telemetry is published, and says which file is old.
    //
    // This used to call the first file it saw the old one. The title screen
    // publishes telemetry on its first frame, and a launcher that answered
    // before the next one had its "Continue" taken for a leftover: nothing
    // refused it, and Kenshi sat at the menu until the launch timed out.
    //
    // Times are file write stamps. Zero means there is no file.
    class RequestFileWatch
    {
    public:
        typedef unsigned long long Stamp;

        RequestFileWatch() : armed_(false), handled_(0), settling_(0) {}

        void Arm(Stamp written)
        {
            armed_ = true;
            handled_ = written;
            settling_ = written;
        }

        // Called once a frame. True once for each new file.
        bool Changed(Stamp written)
        {
            if (!armed_ || written == 0)
                return false;
            if (written != settling_)
            {
                // Changed this frame. Note it and wait: reading now can catch
                // a half-written file. Measured live, an otherwise valid
                // request came back `malformed_request` three times in a row
                // for exactly this reason.
                settling_ = written;
                return false;
            }
            if (written == handled_)
                return false;
            handled_ = written;
            return true;
        }

    private:
        bool armed_;
        Stamp handled_;
        Stamp settling_;
    };
}
