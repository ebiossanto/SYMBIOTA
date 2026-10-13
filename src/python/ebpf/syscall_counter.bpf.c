/*
 * syscall_counter.bpf.c — Programa eBPF: contagem real de syscalls (Linux)
 *
 * Estratégia de saída: MAP (não ring buffer) — leitura robusta e simples
 * via `bpftool map dump`, sem parsing de buffer binário.
 *
 *   tracepoint:sys_enter → filtra pelo PID de interesse
 *                    → incrementa contador por número de syscall
 *
 * Mapas:
 *   counts      : BPF_MAP_TYPE_HASH  chave = u64 id (pid<<32|syscall) → u64 contagem
 *   target_pid  : BPF_MAP_TYPE_ARRAY[0] = u64 pid a observar (0 = todos)
 *   syscall_ids : BPF_MAP_TYPE_HASH  chave = u64 id (pid<<32|syscall) → u32 nr
 *
 * Compilação:
 *   clang -O2 -target bpf -c syscall_counter.bpf.c -o syscall_counter.bpf.o
 *
 * Carregamento (bpftool):
 *   bpftool prog load syscall_counter.bpf.o /sys/fs/bpf/mutacore_syscalls
 *   bpftool prog attach /sys/fs/bpf/mutacore_syscalls \
 *       <id> tracepoint sys_enter:sys_enter_format
 *   bpftool map update .../maps/target_pid ...   # define o PID alvo
 *   bpftool map dump .../maps/counts
 */

#include <linux/bpf.h>
#include <bpf/bpf_helpers.h>

#define MAX_ENTRIES 16384

/* Chave composta: (pid << 32) | syscall_nr */
struct syscall_key {
	__u64 id;
};

/* Valor: contagem de chamadas */
struct syscall_value {
	__u64 count;
	__u32 nr;      /* número do syscall, para resolver o nome */
	__u32 pad;
};

/* nr do syscall por chave — permite reconstruir sem ambiguidade */
struct nr_value {
	__u32 nr;
	__u32 pad;
};

struct {
	__uint(type, BPF_MAP_TYPE_HASH);
	__uint(max_entries, MAX_ENTRIES);
	__type(key, struct syscall_key);
	__type(value, struct syscall_value);
} counts SEC(".maps");

struct {
	__uint(type, BPF_MAP_TYPE_ARRAY);
	__uint(max_entries, 1);
	__type(key, __u32);
	__type(value, __u64);
} target_pid SEC(".maps");

struct {
	__uint(type, BPF_MAP_TYPE_HASH);
	__uint(max_entries, MAX_ENTRIES);
	__type(key, struct syscall_key);
	__type(value, struct nr_value);
} syscall_ids SEC(".maps");

SEC("tracepoint/syscalls/sys_enter")
int mutacore_count_syscalls(struct trace_event_raw_sys_enter *ctx)
{
	__u32 key_index = 0;
	__u64 wanted_pid = 0;
	__u64 current_pid = (__u64)bpf_get_current_pid_tgid() >> 32;
	struct syscall_key key = {};
	struct syscall_value *existing;
	struct syscall_value initial = {};
	struct nr_value *nr_entry;
	struct nr_value nr_initial = {};

	bpf_map_lookup_elem(&target_pid, &key_index, &wanted_pid);
	if (wanted_pid != 0 && wanted_pid != current_pid)
		return 0;

	key.id = (current_pid << 32) | (__u64)ctx->id;

	existing = bpf_map_lookup_elem(&counts, &key);
	if (existing) {
		existing->count += 1;
		return 0;
	}

	initial.count = 1;
	initial.nr = (__u32)ctx->id;
	bpf_map_update_elem(&counts, &key, &initial, BPF_ANY);

	nr_initial.nr = (__u32)ctx->id;
	bpf_map_update_elem(&syscall_ids, &key, &nr_initial, BPF_ANY);
	return 0;
}

char LICENSE[] SEC("license") = "GPL";