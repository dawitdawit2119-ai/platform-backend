class SingletonMeta(type):
    """
    A metaclass that creates a Singleton base class.
    This ensures only one instance of each class exists.
    """
    
    _instances = {}
    
    def __call__(cls, *args, **kwargs):
        """
        This method is called when you instantiate a class.
        It returns the existing instance if one exists,
        otherwise creates a new one.
        """
        if cls not in cls._instances:
            instance = super().__call__(*args, **kwargs)
            cls._instances[cls] = instance
        return cls._instances[cls]
    
    def clear_instance(cls):
        """
        Clear the instance for a specific class.
        Useful for testing or resetting state.
        """
        if cls in cls._instances:
            del cls._instances[cls]
    
    @classmethod
    def clear_all(mcs):
        """
        Clear all singleton instances.
        """
        mcs._instances.clear()



import threading
import time
from typing import Any, Dict

class ThreadSafeSingletonMeta(type):
    """
    Thread-safe Singleton metaclass.
    Uses double-checked locking pattern.
    """
    
    _instances: Dict[type, Any] = {}
    _locks: Dict[type, threading.Lock] = {}
    
    def __call__(cls, *args, **kwargs):
        # Create a lock for this class if it doesn't exist
        if cls not in cls._locks:
            cls._locks[cls] = threading.Lock()
        
        # First check (without lock) for performance
        if cls not in cls._instances:
            with cls._locks[cls]:
                # Second check (with lock) for thread safety
                if cls not in cls._instances:
                    instance = super().__call__(*args, **kwargs)
                    cls._instances[cls] = instance
        
        return cls._instances[cls]