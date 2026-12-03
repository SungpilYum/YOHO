"""Windows editor distribution. Shares the Full edition's project format."""
if __name__ == '__main__':
    from multiprocessing import freeze_support
    freeze_support()
    from yoho.app import main
    main(light=True)
