use strict;
use warnings;

use File::Spec;
use File::Temp qw(tempdir);
use FindBin;
use IO::Socket::INET;
use Test::More tests => 7;

use lib File::Spec->catdir($FindBin::Bin, '..', 'lib');
use lib File::Spec->catdir($FindBin::Bin, '..', 'lib', 'cats-problem');

use CATS::Spawner::Default;
use CATS::Spawner::Program;

{
    package TestLogger;

    sub new { bless { dump => '' }, $_[0] }
    sub msg { my $self = shift; $self->{dump} .= join '', @_; $self->{dump} }
    sub dump_write { $_[0]->{dump} .= $_[1] }
}

my $dir = tempdir(CLEANUP => 1);
my $run_dir = File::Spec->catdir($dir, 'run');
mkdir $run_dir or die $!;
my $sp = File::Spec->catfile($FindBin::Bin, '..', 'cmd', 'sp-sandbox');

sub make_spawner {
    my $log = TestLogger->new;
    my $stdout = File::Spec->catfile($run_dir, 'stdout.txt');
    my $stderr = File::Spec->catfile($run_dir, 'stderr.txt');
    unlink $_ for map File::Spec->catfile($run_dir, $_), qw(stdout.txt stderr.txt report.txt);
    CATS::Spawner::Default->new({
        logger => $log,
        path => $sp,
        run_dir => $run_dir,
        stdout_file => $stdout,
        stderr_file => $stderr,
        save_stdout => $stdout,
        save_stderr => $stderr,
        save_report => File::Spec->catfile($run_dir, 'report.txt'),
        json => 1,
    });
}

sub start_server {
    my $server = IO::Socket::INET->new(
        LocalAddr => '127.0.0.1', LocalPort => 0, Proto => 'tcp', Listen => 1, ReuseAddr => 1,
    ) or die $!;
    my $port = $server->sockport;
    my $pid = fork // die $!;
    if (!$pid) {
        $SIG{ALRM} = sub { die "accept timeout\n" };
        alarm 10;
        if (my $client = $server->accept) {
            print {$client} "HTTP/1.0 200 OK\r\nContent-Length: 0\r\n\r\n";
            close $client;
        }
        exit 0;
    }
    close $server;
    ($pid, $port);
}

sub stop_server {
    my ($pid) = @_;
    kill 'TERM', $pid;
    waitpid $pid, 0;
}

sub client_program {
    my ($port, %opts) = @_;
    CATS::Spawner::Program->new("{$^X}", [
        '-MIO::Socket::INET', '-e',
        '{my $s = IO::Socket::INET->new(PeerAddr => q(127.0.0.1), PeerPort => shift, '
        . 'Proto => q(tcp), Timeout => 2) or exit 1; print qq(network-ok\n);}',
        '{' . $port . '}',
    ], \%opts);
}

SKIP: {
    skip 'network sandbox test requires root on Linux', 7 if $^O eq 'MSWin32' || $> != 0;

    my ($pid, $port) = start_server;
    my $spawner = make_spawner;
    my $report = $spawner->run({}, client_program($port,
        active_connections => 1, env => { CATS_SP_SANDBOX_SECCOMP => 1 }));
    stop_server($pid);
    is $report->items->[0]->{exit_code}, 0, 'positive allowance permits network';
    is_deeply $spawner->stdout_lines_chomp, [ 'network-ok' ], 'network response completes';

    ($pid, $port) = start_server;
    $spawner = make_spawner;
    $report = $spawner->run({}, client_program($port, active_connections => 0));
    stop_server($pid);
    isnt $report->items->[0]->{exit_code}, 0, 'zero allowance blocks network';

    ($pid, $port) = start_server;
    $spawner = make_spawner;
    $report = $spawner->run({}, client_program($port));
    stop_server($pid);
    is $report->items->[0]->{exit_code}, 0, 'omitted allowance preserves legacy network access';

    ($pid, $port) = start_server;
    $spawner = make_spawner;
    my $blocked = client_program($port, active_connections => 0, stdout => 'blocked.txt');
    my $allowed = client_program($port,
        active_connections => 1, stdout => 'allowed.txt', env => { CATS_SP_SANDBOX_SECCOMP => 1 });
    $report = $spawner->run({}, $blocked, $allowed);
    stop_server($pid);
    is scalar @{$report->items}, 2, 'both programs ran';
    isnt $report->items->[0]->{exit_code}, 0, 'blocked program remains offline in a mixed run';
    is $report->items->[1]->{exit_code}, 0, 'allowed program has network in a mixed run';
}
