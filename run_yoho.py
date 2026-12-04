if __name__ == "__main__":
    from multiprocessing import freeze_support
    from yoho.process_bootstrap import start_frozen_worker
    start_frozen_worker(freeze_support)
    import sys
    if sys.argv[1:2] == ['--benchmark-moss']:
        from yoho.asr_benchmark import run
        sys.exit(run(sys.argv[2:]))
    from yoho.app import main
    main()
